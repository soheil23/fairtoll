"""Hosted MCP server at /mcp: the same four endpoints as MCP tools, each tool call
paid over x402 inside the MCP message (spec: coinbase/x402 specs/transports-v2/mcp.md).

Flow per tool call: the server quotes a price (same randomized grid and the same
10-minute deterministic quote as the HTTP routes); an unpaid call returns a tool
result with isError=true carrying PaymentRequired (that is the quote); the client
retries with the signed payment in _meta["x402/payment"]; the server verifies,
runs the tool, settles, and returns the data with _meta["x402/payment-response"].
Every call is logged like an HTTP request, with path "/mcp".
"""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from mcp.server.mcpserver import Context, MCPServer
from mcp.types import CallToolResult, TextContent
from x402.http.types import PaymentOption
from x402.mcp.server_async import PaymentWrapperConfig, create_payment_wrapper
from x402.mcp.types import MCPToolResult, ResourceInfo

from app import guard, log, pricing
from app.endpoints import public_data as ep

TOOLS = {
    "web_search": ("GET /v1/search", "Web search (Google results): title, url, snippet."),
    "weather": ("GET /v1/weather", "Current weather and 24h hourly forecast for a lat/lon."),
    "wiki": ("GET /v1/wiki", "Plain-text summary of a Wikipedia article by title."),
    "arxiv_search": ("GET /v1/arxiv", "Search arXiv papers: title, authors, abstract, link."),
}

_resource_server = None
_pay_to = None
_network = None

mcp = MCPServer(
    "fairtoll",
    instructions=(
        "Pay-per-call data tools paid in USDC on Base over x402, inside the MCP call. "
        "Call a tool without payment to receive its price (a tool result with isError=true "
        "containing PaymentRequired); retry with the signed payment in _meta['x402/payment']. "
        "Prices are drawn per request from a small grid ($0.001 to $0.25) as part of an "
        "academic pricing experiment; the same call retried within ten minutes gets the same price."
    ),
)


def configure(resource_server, pay_to: str, network: str) -> None:
    global _resource_server, _pay_to, _network
    _resource_server, _pay_to, _network = resource_server, pay_to, network


def _meta_dict(ctx: Context) -> dict[str, Any]:
    """Request _meta as a plain dict. MCP SDK 2.x gives a TypedDict (a dict);
    1.x gave a pydantic model with extra keys in model_extra."""
    try:
        m = ctx.request_context.meta
    except Exception:
        return {}
    if m is None:
        return {}
    if isinstance(m, dict):
        return dict(m)
    extra = getattr(m, "model_extra", None) or {}
    try:
        base = m.model_dump(by_alias=True, exclude_none=True)
    except Exception:
        base = {}
    return {**base, **extra}


def _client_ip(ctx: Context) -> str | None:
    h = ctx.headers or {}
    xff = h.get("x-forwarded-for") or h.get("X-Forwarded-For")
    if xff:
        return xff.split(",")[0].strip()
    try:
        return ctx.request_context.request.client.host
    except Exception:
        return None


def _paid_amount(meta: dict[str, Any]) -> int | None:
    try:
        return int(meta["x402/payment"]["accepted"]["amount"])
    except Exception:
        return None


def _payer(meta: dict[str, Any]) -> str | None:
    try:
        return meta["x402/payment"]["payload"]["authorization"]["from"]
    except Exception:
        return None


def _to_call_tool_result(r: MCPToolResult) -> CallToolResult:
    content = [TextContent(type="text", text=c.get("text", "")) for c in (r.content or []) if c.get("type") == "text"]
    return CallToolResult(content=content, structured_content=r.structured_content, is_error=bool(r.is_error), meta=r.meta)


async def _run(tool: str, args: dict[str, Any], ctx: Context, fn) -> CallToolResult:
    endpoint, desc = TOOLS[tool]
    t0 = time.perf_counter()
    meta = _meta_dict(ctx)
    iph = log.ip_hash(_client_ip(ctx))
    payer = _payer(meta)
    refused = guard.check(endpoint, payer, iph)
    if refused is not None:
        status_code, reason = refused
        log.insert({"id": log.new_id(), "ts": log.now(), "endpoint": endpoint, "path": "/mcp", "query": log.dumps(args),
                    "outcome": f"refused_{reason}", "status": status_code, "user_agent": (ctx.headers or {}).get("user-agent"),
                    "ip_hash": iph, "had_payment_header": int("x402/payment" in meta)})
        return CallToolResult(content=[TextContent(type="text", text=json.dumps({"error": reason, "detail": "paid volume limit reached; try later"}))], is_error=True)

    quote_key = hashlib.sha256(f"{endpoint}|{log.dumps(args)}|{iph}|{int(time.time() // 600)}".encode()).hexdigest()[:16]
    q = pricing.quote(endpoint, args, seed=quote_key)
    amt = _paid_amount(meta)
    if amt is not None:
        honored = pricing.quote_for_amount(endpoint, amt)
        if honored is not None:
            q = honored
    log_id = log.new_id()
    log.insert({"id": log_id, "ts": log.now(), "endpoint": endpoint, "path": "/mcp", "query": log.dumps(args),
                "price_usd": q.price_usd, "price_arm": q.arm, "quote_key": quote_key, "outcome": "quoted",
                "user_agent": (ctx.headers or {}).get("user-agent"), "ip_hash": iph, "had_payment_header": int("x402/payment" in meta)})

    rs = _resource_server
    if not getattr(rs, "_initialized", False):
        await rs.initialize()
    accepts = rs.build_payment_requirements(PaymentOption(scheme="exact", pay_to=_pay_to, price=q.price_str, network=_network))
    cfg = PaymentWrapperConfig(accepts=accepts, resource=ResourceInfo(url=f"mcp://tool/{tool}", description=desc, mime_type="application/json", service_name="fairtoll"))

    async def handler(a: dict[str, Any], _tool_ctx) -> MCPToolResult:
        data = await fn(**a)
        return MCPToolResult(content=[{"type": "text", "text": json.dumps(data)}], structured_content=data)

    result = await create_payment_wrapper(rs, cfg)(handler)(args, {"_meta": meta, "toolName": tool})

    fields: dict[str, Any] = {"latency_ms": (time.perf_counter() - t0) * 1000, "status": 200}
    resp = (result.meta or {}).get("x402/payment-response") if result.meta else None
    if resp and resp.get("success"):
        fields.update(outcome="paid", payer=resp.get("payer"), tx=resp.get("transaction"), network=resp.get("network"), amount_atomic=str(amt) if amt is not None else None)
    elif "x402/payment" in meta:
        err = ""
        try:
            err = (result.structured_content or {}).get("error", "") or ""
        except Exception:
            pass
        fields.update(outcome="settle_failed" if "ettle" in err else "verify_failed" if "erif" in err or "nvalid" in err else "payment_rejected", status=402)
    else:
        fields.update(status=402)
    log.update(log_id, **fields)
    return _to_call_tool_result(result)


@mcp.tool(name="web_search", description="Web search (Google results): title, url, snippet. Pay-per-call over x402; call without payment to get the price.")
async def web_search(query: str, count: int = 5, ctx: Context = None) -> CallToolResult:
    count = max(1, min(int(count), 10))
    return await _run("web_search", {"q": query, "count": count}, ctx, lambda q, count: ep.search(q=q, count=count))


@mcp.tool(name="weather", description="Current weather and 24h hourly forecast for a latitude/longitude (Open-Meteo). Pay-per-call over x402.")
async def weather(lat: float, lon: float, ctx: Context = None) -> CallToolResult:
    return await _run("weather", {"lat": lat, "lon": lon}, ctx, lambda lat, lon: ep.weather(lat=lat, lon=lon))


@mcp.tool(name="wiki", description="Plain-text summary of a Wikipedia article by title. Pay-per-call over x402.")
async def wiki(title: str, lang: str = "en", ctx: Context = None) -> CallToolResult:
    return await _run("wiki", {"title": title, "lang": lang}, ctx, lambda title, lang: ep.wiki(title=title, lang=lang))


@mcp.tool(name="arxiv_search", description="Search arXiv: title, authors, abstract, link. Pay-per-call over x402.")
async def arxiv_search(query: str, max_results: int = 5, ctx: Context = None) -> CallToolResult:
    max_results = max(1, min(int(max_results), 20))
    return await _run("arxiv_search", {"q": query, "max_results": max_results}, ctx, lambda q, max_results: ep.arxiv(q=q, max_results=max_results))


@mcp.tool(name="price_grid", description="Free: the price grids (USD) each tool draws from, and the assumed marginal cost the pricing policy reasons from.")
async def price_grid() -> dict[str, Any]:
    return {tool: {"grid_usd": pricing.grid(endpoint), "assumed_marginal_cost_usd": pricing.assumed_mc(endpoint)} for tool, (endpoint, _) in TOOLS.items()}
