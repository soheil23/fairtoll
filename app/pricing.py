"""Pricing policy.

Today: a fixed list price per endpoint with an optional randomized multiplier,
so the log has price variation from day one. Later: the forest pricing agent
plugs in here (same signature: request context in, price out).
"""
from __future__ import annotations

import random
from dataclasses import dataclass

# Floor pricing (decided 2026-11-20): the CDP facilitator minimum is $0.001/call,
# so list at the floor and vary upward.
LIST_PRICE_USD: dict[str, float] = {
    "GET /v1/weather": 0.001,
    "GET /v1/wiki": 0.001,
    "GET /v1/arxiv": 0.001,
    "GET /v1/search": 0.001,
}

# Experimental arms: multiplier applied to the list price. Equal weights.
ARMS: dict[str, float] = {"x1": 1.0, "x2": 2.0, "x4": 4.0}


@dataclass(frozen=True)
class Quote:
    price_usd: float
    arm: str

    @property
    def price_str(self) -> str:
        # x402 Money string, e.g. "$0.002"
        return f"${self.price_usd:.6f}".rstrip("0").rstrip(".")


def quote(endpoint: str, query: dict | None = None, seed: str | None = None) -> Quote:
    """Price for this request. With a seed the draw is deterministic, so an agent
    that retries the same request with a payment attached sees the same price."""
    base = LIST_PRICE_USD.get(endpoint, 0.005)
    rng = random.Random(seed) if seed is not None else random
    arm = rng.choice(list(ARMS))
    return Quote(price_usd=round(base * ARMS[arm], 6), arm=arm)


def quote_for_amount(endpoint: str, amount_atomic: int) -> Quote | None:
    """If an agent pays an amount that is one of our live arm prices for this
    endpoint, honor it (returns the matching Quote); else None."""
    base = LIST_PRICE_USD.get(endpoint, 0.005)
    for arm, mult in ARMS.items():
        price = round(base * mult, 6)
        if int(round(price * 1_000_000)) == amount_atomic:
            return Quote(price_usd=price, arm=arm)
    return None
