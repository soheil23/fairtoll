"""Endpoint handlers. Each wraps a public data source; no keys needed except Brave."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET

import httpx
from fastapi import APIRouter, HTTPException, Query

router = APIRouter(prefix="/v1")
_client = httpx.AsyncClient(timeout=15, headers={"User-Agent": "fairtoll/0.1 (research; contact via fairtoll.dev)"})


@router.get("/weather")
async def weather(lat: float = Query(..., ge=-90, le=90), lon: float = Query(..., ge=-180, le=180)):
    """Current weather and 24h hourly forecast for a coordinate (Open-Meteo)."""
    r = await _client.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": lat,
            "longitude": lon,
            "current": "temperature_2m,precipitation,wind_speed_10m,weather_code",
            "hourly": "temperature_2m,precipitation_probability",
            "forecast_days": 1,
        },
    )
    if r.status_code != 200:
        raise HTTPException(502, "upstream error")
    d = r.json()
    return {"lat": lat, "lon": lon, "current": d.get("current"), "hourly": d.get("hourly"), "source": "open-meteo.com"}


@router.get("/wiki")
async def wiki(title: str = Query(..., min_length=1, max_length=200), lang: str = Query("en", pattern="^[a-z]{2,3}$")):
    """Plain-text summary of a Wikipedia article."""
    r = await _client.get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{title}")
    if r.status_code == 404:
        raise HTTPException(404, "no such article")
    if r.status_code != 200:
        raise HTTPException(502, "upstream error")
    d = r.json()
    return {
        "title": d.get("title"),
        "description": d.get("description"),
        "extract": d.get("extract"),
        "url": (d.get("content_urls") or {}).get("desktop", {}).get("page"),
        "license": "CC BY-SA 4.0",
        "source": "wikipedia.org",
    }


@router.get("/arxiv")
async def arxiv(q: str = Query(..., min_length=1, max_length=300), max_results: int = Query(5, ge=1, le=25)):
    """Search arXiv; returns title, authors, abstract, link per paper."""
    r = await _client.get(
        "https://export.arxiv.org/api/query",
        params={"search_query": q, "start": 0, "max_results": max_results, "sortBy": "relevance"},
    )
    if r.status_code != 200:
        raise HTTPException(502, "upstream error")
    ns = {"a": "http://www.w3.org/2005/Atom"}
    root = ET.fromstring(r.text)
    out = []
    for e in root.findall("a:entry", ns):
        out.append(
            {
                "id": (e.findtext("a:id", default="", namespaces=ns) or "").strip(),
                "title": " ".join((e.findtext("a:title", default="", namespaces=ns) or "").split()),
                "authors": [a.findtext("a:name", default="", namespaces=ns) for a in e.findall("a:author", ns)],
                "published": e.findtext("a:published", default="", namespaces=ns),
                "summary": " ".join((e.findtext("a:summary", default="", namespaces=ns) or "").split()),
            }
        )
    return {"query": q, "results": out, "source": "arxiv.org"}


@router.get("/search")
async def search(q: str = Query(..., min_length=1, max_length=400), count: int = Query(5, ge=1, le=10)):
    """Web search. Upstream: Serper (Google results) when SERPER_API_KEY is set,
    else Brave Search when BRAVE_API_KEY is set. Called only after payment settles."""
    serper = os.environ.get("SERPER_API_KEY")
    brave = os.environ.get("BRAVE_API_KEY")
    if serper:
        r = await _client.post(
            "https://google.serper.dev/search",
            json={"q": q, "num": count},
            headers={"X-API-KEY": serper, "Content-Type": "application/json"},
        )
        if r.status_code != 200:
            raise HTTPException(502, "upstream error")
        organic = r.json().get("organic") or []
        return {
            "query": q,
            "results": [{"title": w.get("title"), "url": w.get("link"), "snippet": w.get("snippet")} for w in organic[:count]],
            "source": "google.com via serper.dev",
        }
    if brave:
        r = await _client.get(
            "https://api.search.brave.com/res/v1/web/search",
            params={"q": q, "count": count},
            headers={"X-Subscription-Token": brave, "Accept": "application/json"},
        )
        if r.status_code != 200:
            raise HTTPException(502, "upstream error")
        web = (r.json().get("web") or {}).get("results") or []
        return {
            "query": q,
            "results": [{"title": w.get("title"), "url": w.get("url"), "snippet": w.get("description")} for w in web],
            "source": "brave.com",
        }
    raise HTTPException(503, "search not enabled on this deployment")
