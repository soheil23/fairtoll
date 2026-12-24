"""Spend and abuse guards for subsidized endpoints (2026-12-23).

Upstream cost is only incurred after a payment settles, so bare quotes cost
nothing; these guards bound the *paid* volume on routes where we pay retail
upstream. Both checks run before a price is quoted, so a refused request never
takes a payment.

  FAIRTOLL_SEARCH_UPSTREAM_COST_USD  what one paid search costs us upstream (default 0.001, Serper small pack)
  FAIRTOLL_SEARCH_MONTHLY_CAP_USD    hard ceiling on upstream spend per UTC month (default 50)
  FAIRTOLL_SEARCH_CLIENT_HOURLY      max paid searches per client per hour (default 100)
  FAIRTOLL_SEARCH_CLIENT_MONTHLY     max paid searches per client per UTC month (default 5000)
"""
from __future__ import annotations

import base64
import json
import os
import time
from datetime import datetime, timezone

from app import log

GUARDED = {"GET /v1/search"}
UPSTREAM_COST = float(os.environ.get("FAIRTOLL_SEARCH_UPSTREAM_COST_USD", "0.001"))
MONTHLY_CAP = float(os.environ.get("FAIRTOLL_SEARCH_MONTHLY_CAP_USD", "50"))
CLIENT_HOURLY = int(os.environ.get("FAIRTOLL_SEARCH_CLIENT_HOURLY", "100"))
CLIENT_MONTHLY = int(os.environ.get("FAIRTOLL_SEARCH_CLIENT_MONTHLY", "5000"))


def _month_start_ts() -> float:
    now = datetime.now(timezone.utc)
    return datetime(now.year, now.month, 1, tzinfo=timezone.utc).timestamp()


def payer_from_header(h: str | None) -> str | None:
    """Payer address from an x402 v2 exact-EVM payment header, if parseable."""
    if not h:
        return None
    try:
        d = json.loads(base64.b64decode(h + "=" * (-len(h) % 4)))
        return (d.get("payload", {}).get("authorization", {}) or {}).get("from")
    except Exception:
        return None


def check(endpoint: str, payer: str | None, ip_hash: str | None) -> tuple[int, str] | None:
    """None if the request may proceed; else (http_status, reason)."""
    if endpoint not in GUARDED:
        return None
    spent = log.count_paid(endpoint, since_ts=_month_start_ts()) * UPSTREAM_COST
    if spent >= MONTHLY_CAP:
        return 503, "budget_exhausted"
    for since, limit, reason in ((time.time() - 3600, CLIENT_HOURLY, "client_rate_limit"),
                                 (_month_start_ts(), CLIENT_MONTHLY, "client_monthly_limit")):
        n = log.count_paid(endpoint, since_ts=since, payer=payer) if payer else 0
        if not payer or n == 0:
            n = max(n, log.count_paid(endpoint, since_ts=since, ip_hash=ip_hash))
        if n >= limit:
            return 429, reason
    return None


def status(endpoint: str = "GET /v1/search") -> dict:
    paid = log.count_paid(endpoint, since_ts=_month_start_ts())
    return {
        "endpoint": endpoint,
        "paid_calls_this_month": paid,
        "upstream_spend_usd": round(paid * UPSTREAM_COST, 3),
        "monthly_cap_usd": MONTHLY_CAP,
        "client_hourly_limit": CLIENT_HOURLY,
        "client_monthly_limit": CLIENT_MONTHLY,
    }
