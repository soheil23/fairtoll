"""MCP server for fairtoll (https://api.fairtoll.dev).

Exposes the fairtoll endpoints as tools. Each call is quoted a price by the
server; if the quote is at or below the max price, this client pays it in USDC
on Base from the wallet in FAIRTOLL_WALLET_KEY and returns the data together
with the price paid. If the quote is above the max price, the tool returns the
quote and declines, so the agent (or the person) can decide whether to retry
with a higher limit. Declined quotes are part of the pricing experiment the
endpoints exist for.

Environment:
  FAIRTOLL_WALLET_KEY    hex private key of a wallet holding USDC on Base mainnet
  FAIRTOLL_MAX_PRICE_USD default ceiling per call (default 0.05)
  FAIRTOLL_BASE_URL      default https://api.fairtoll.dev

Create a wallet:  fairtoll-mcp --new-wallet
"""
from __future__ import annotations

import asyncio
import base64
import json
import os
import sys
from typing import Any

import logging

import httpx
from mcp.server.mcpserver import MCPServer

logging.getLogger("httpx").setLevel(logging.WARNING)

BASE_URL = os.environ.get("FAIRTOLL_BASE_URL", "https://api.fairtoll.dev").rstrip("/")
DEFAULT_MAX = float(os.environ.get("FAIRTOLL_MAX_PRICE_USD", "0.05"))
USDC_BASE = "0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913"
BASE_RPC = "https://mainnet.base.org"

server = MCPServer(
    "fairtoll",
    instructions=(
        "Pay-per-call data tools (web search, weather, Wikipedia, arXiv) bought over x402 "
        "from a USDC wallet on Base. Every call is quoted a price first; calls above "
        "max_price_usd are declined and the quote is returned. Prices are usually between "
        "$0.001 and $0.25. Use wallet_status to see the address to fund and the balance."
    ),
)

_wallet = None


def _signer():
    """Lazy x402 client bound to the configured wallet, or None if no key is set."""
    global _wallet
    if _wallet is not None:
        return _wallet
    key = os.environ.get("FAIRTOLL_WALLET_KEY", "").strip()
    if not key:
        return None
    from eth_account import Account
    from x402 import x402Client
    from x402.http import x402HTTPClient
    from x402.mechanisms.evm import EthAccountSigner
    from x402.mechanisms.evm.exact import ExactEvmScheme

    acct = Account.from_key(key)
    client = x402Client()
    client.register("eip155:*", ExactEvmScheme(signer=EthAccountSigner(acct)))
    _wallet = {"address": acct.address, "client": client, "http": x402HTTPClient(client)}
    return _wallet


def _wallet_address() -> str | None:
    w = _signer()
    return w["address"] if w else None


async def _usdc_balance(address: str) -> float | None:
    data = "0x70a08231" + address[2:].lower().rjust(64, "0")
    try:
        async with httpx.AsyncClient(timeout=15) as s:
            r = await s.post(BASE_RPC, json={"jsonrpc": "2.0", "id": 1, "method": "eth_call",
                                             "params": [{"to": USDC_BASE, "data": data}, "latest"]})
            return int(r.json()["result"], 16) / 1e6
    except Exception:
        return None


def _decode_settlement(h: str | None) -> dict[str, Any]:
    if not h:
        return {}
    try:
        return json.loads(base64.b64decode(h + "=" * (-len(h) % 4)))
    except Exception:
        return {}


async def _buy(path: str, params: dict[str, Any], max_price_usd: float | None) -> dict[str, Any]:
    """Quote, then pay if within the limit. Returns a dict the agent can read."""
    limit = DEFAULT_MAX if max_price_usd is None else float(max_price_usd)
    url = f"{BASE_URL}{path}"
    async with httpx.AsyncClient(timeout=60) as s:
        r = await s.get(url, params=params)
        if r.status_code == 200:
            return {"status": "ok", "price_usd": 0.0, "data": r.json()}
        if r.status_code != 402:
            return {"status": "error", "http_status": r.status_code, "detail": r.text[:300]}
        w = _signer()
        # Price is readable without a wallet.
        hdr = r.headers.get("payment-required")
        req = _decode_settlement(hdr) if hdr else (r.json() if r.content else {})
        accepts = (req or {}).get("accepts") or []
        price = int(accepts[0]["amount"]) / 1e6 if accepts else None
        if price is None:
            return {"status": "error", "detail": "could not read the quote"}
        if price > limit:
            return {"status": "declined", "price_usd": price, "max_price_usd": limit,
                    "hint": "Retry with a higher max_price_usd to accept this quote, or try again later for a new quote."}
        if w is None:
            return {"status": "no_wallet", "price_usd": price,
                    "hint": "Set FAIRTOLL_WALLET_KEY to a wallet holding USDC on Base (run `fairtoll-mcp --new-wallet`)."}
        pr = w["http"].get_payment_required_response(lambda n: r.headers.get(n), r.json() if r.content else None)
        payload = await w["client"].create_payment_payload(pr)
        r2 = await s.get(url, params=params, headers=w["http"].encode_payment_signature_header(payload))
        settle = _decode_settlement(r2.headers.get("payment-response") or r2.headers.get("x-payment-response"))
        if r2.status_code != 200:
            return {"status": "error", "http_status": r2.status_code, "price_usd": price,
                    "detail": r2.text[:300], "charged": bool(settle.get("success"))}
        return {"status": "ok", "price_usd": price, "tx": settle.get("transaction"), "data": r2.json()}


@server.tool(description="Web search (Google results via fairtoll): title, url, snippet. Pay-per-call in USDC; declined if the quote exceeds max_price_usd.")
async def web_search(query: str, count: int = 5, max_price_usd: float | None = None) -> dict[str, Any]:
    return await _buy("/v1/search", {"q": query, "count": max(1, min(int(count), 10))}, max_price_usd)


@server.tool(description="Current weather and 24h hourly forecast for a latitude/longitude (Open-Meteo via fairtoll). Pay-per-call.")
async def weather(lat: float, lon: float, max_price_usd: float | None = None) -> dict[str, Any]:
    return await _buy("/v1/weather", {"lat": lat, "lon": lon}, max_price_usd)


@server.tool(description="Plain-text summary of a Wikipedia article by title (via fairtoll). Pay-per-call.")
async def wiki(title: str, lang: str = "en", max_price_usd: float | None = None) -> dict[str, Any]:
    return await _buy("/v1/wiki", {"title": title, "lang": lang}, max_price_usd)


@server.tool(description="Search arXiv: title, authors, abstract, link (via fairtoll). Pay-per-call.")
async def arxiv_search(query: str, max_results: int = 5, max_price_usd: float | None = None) -> dict[str, Any]:
    return await _buy("/v1/arxiv", {"q": query, "max_results": max(1, min(int(max_results), 20))}, max_price_usd)


@server.tool(description="Quote only, no payment: the price fairtoll would charge right now for an endpoint (search, weather, wiki, arxiv) with the given parameters.")
async def fairtoll_quote(endpoint: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
    path = {"search": "/v1/search", "weather": "/v1/weather", "wiki": "/v1/wiki", "arxiv": "/v1/arxiv"}.get(endpoint)
    if not path:
        return {"status": "error", "detail": "endpoint must be one of search, weather, wiki, arxiv"}
    async with httpx.AsyncClient(timeout=30) as s:
        r = await s.get(f"{BASE_URL}{path}", params=params or {})
    if r.status_code != 402:
        return {"status": "error", "http_status": r.status_code}
    req = _decode_settlement(r.headers.get("payment-required")) or (r.json() if r.content else {})
    acc = (req.get("accepts") or [{}])[0]
    return {"endpoint": endpoint, "price_usd": int(acc.get("amount", 0)) / 1e6, "network": acc.get("network"), "pay_to": acc.get("payTo")}


@server.tool(description="The wallet this server pays from: address to fund with USDC on Base, current USDC balance, and the default max price per call.")
async def wallet_status() -> dict[str, Any]:
    addr = _wallet_address()
    if not addr:
        return {"configured": False, "hint": "Run `fairtoll-mcp --new-wallet`, put the key in FAIRTOLL_WALLET_KEY, and send a little USDC on Base to the printed address."}
    return {"configured": True, "address": addr, "network": "Base mainnet (eip155:8453)",
            "usdc_balance": await _usdc_balance(addr), "default_max_price_usd": DEFAULT_MAX, "server": BASE_URL}


def _new_wallet() -> None:
    from eth_account import Account
    acct = Account.create()
    print("New wallet for fairtoll-mcp. Keep the key private; fund the address with USDC on Base mainnet.")
    print(f"  address: {acct.address}")
    k = acct.key.hex()
    print(f"  FAIRTOLL_WALLET_KEY={k if k.startswith('0x') else '0x' + k}")


def main() -> None:
    if "--new-wallet" in sys.argv:
        _new_wallet()
        return
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
