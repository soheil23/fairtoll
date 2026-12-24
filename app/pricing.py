"""Pricing policy.

Design (2026-12-23): each endpoint has an *assumed marginal cost*, set as if we
bought upstream at a wholesaler's rate even though this deployment pays retail
(or a monthly subscription). The pricing policy reasons from that assumed cost;
the subsidy is the gap between retail and the assumed cost and is a research
expense. Today the policy is a randomized grid of absolute prices per endpoint,
log-spaced so that it crosses the region where buyer clients' auto-pay caps
sit (most x402 clients pay anything up to about $0.10 without asking). Later:
the forest pricing agent plugs in here with the same signature.

Arms are labelled by price ("p0.010") so a grid change never relabels an old row.
"""
from __future__ import annotations

import json
import os
import random
from dataclasses import dataclass

# Assumed wholesale marginal cost per call, USD. Free public sources: 0.
# Search: retail is $1 per 1,000 (Serper small pack) to $5 per 1,000 (Brave);
# Serper's largest pack is $0.30 per 1,000, so the policy assumes $0.0003.
ASSUMED_MC_USD: dict[str, float] = {
    "GET /v1/weather": 0.0,
    "GET /v1/wiki": 0.0,
    "GET /v1/arxiv": 0.0,
    "GET /v1/search": 0.0003,
}

# Randomized price grid per endpoint (USD, equal weights). CDP facilitator
# minimum is $0.001. Free-data routes reach $0.25 to find where client caps
# bind; search spans the resold-search market ($0.003-0.011 for resold Exa,
# $0.10 at AIsa) from below.
_DEFAULT_GRIDS: dict[str, list[float]] = {
    "GET /v1/weather": [0.001, 0.01, 0.05, 0.10, 0.25],
    "GET /v1/wiki": [0.001, 0.01, 0.05, 0.10, 0.25],
    "GET /v1/arxiv": [0.001, 0.01, 0.05, 0.10, 0.25],
    "GET /v1/search": [0.001, 0.003, 0.01, 0.03],
}


def _load_grids() -> dict[str, list[float]]:
    """Optional override: FAIRTOLL_GRIDS='{"GET /v1/search":[0.001,0.01]}'."""
    grids = {k: list(v) for k, v in _DEFAULT_GRIDS.items()}
    raw = os.environ.get("FAIRTOLL_GRIDS")
    if raw:
        for k, v in json.loads(raw).items():
            grids[k] = [float(x) for x in v]
    for k, v in grids.items():
        if not v or min(v) < 0.001:
            raise ValueError(f"grid for {k} must be non-empty with prices >= $0.001")
    return grids


PRICE_GRID_USD: dict[str, list[float]] = _load_grids()
_FALLBACK_GRID = [0.005]


def arm_label(price_usd: float) -> str:
    return f"p{price_usd:.3f}"


@dataclass(frozen=True)
class Quote:
    price_usd: float
    arm: str

    @property
    def price_str(self) -> str:
        # x402 Money string, e.g. "$0.002"
        return f"${self.price_usd:.6f}".rstrip("0").rstrip(".")


def grid(endpoint: str) -> list[float]:
    return PRICE_GRID_USD.get(endpoint, _FALLBACK_GRID)


def quote(endpoint: str, query: dict | None = None, seed: str | None = None) -> Quote:
    """Price for this request. With a seed the draw is deterministic, so an agent
    that retries the same request with a payment attached sees the same price."""
    rng = random.Random(seed) if seed is not None else random
    price = rng.choice(grid(endpoint))
    return Quote(price_usd=round(price, 6), arm=arm_label(price))


def quote_for_amount(endpoint: str, amount_atomic: int) -> Quote | None:
    """If an agent pays an amount that is one of our live grid prices for this
    endpoint, honor it (returns the matching Quote); else None."""
    for price in grid(endpoint):
        if int(round(price * 1_000_000)) == amount_atomic:
            return Quote(price_usd=round(price, 6), arm=arm_label(price))
    return None


def assumed_mc(endpoint: str) -> float:
    return ASSUMED_MC_USD.get(endpoint, 0.0)
