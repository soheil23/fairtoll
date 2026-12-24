"""Bazaar keep-alive: one settled payment per listed endpoint.

The Coinbase Bazaar drops a resource that has had no settlement for 30 days, and
lists a new one only after its first settled payment. This script pays each
endpoint once from the buyer wallet. Quotes are randomized, so it varies a
nonce in the query until the cheapest arm ($0.001) is quoted, then pays that.
Our own payer address is in the log, so these rows are filtered out of any
analysis.

Usage: python scripts/keepalive.py <base_url> <private_key_file> [--dry-run]
Runs on the server from the systemd timer in deploy/ (twice a month).
"""
from __future__ import annotations

import asyncio
import sys
import time

import httpx
from eth_account import Account
from x402 import x402Client
from x402.http import x402HTTPClient
from x402.mechanisms.evm import EthAccountSigner
from x402.mechanisms.evm.exact import ExactEvmScheme

ENDPOINTS = {
    "/v1/weather": {"lat": "41.31", "lon": "-72.92"},
    "/v1/wiki": {"title": "Yale_University"},
    "/v1/arxiv": {"q": "pricing", "max_results": "1"},
    "/v1/search": {"q": "fairtoll keepalive", "count": "3"},
}
TARGET_ATOMIC = 1000  # $0.001
MAX_TRIES = 30


async def cheapest_quote(s: httpx.AsyncClient, http: x402HTTPClient, url: str, params: dict):
    """Vary a nonce until the $0.001 arm is quoted; return (url_with_params, pr, amount)."""
    best = None
    for i in range(MAX_TRIES):
        p = dict(params, n=f"{int(time.time())}-{i}")
        r = await s.get(url, params=p)
        if r.status_code != 402:
            raise RuntimeError(f"{url} returned {r.status_code}, expected 402")
        pr = http.get_payment_required_response(lambda n: r.headers.get(n), r.json() if r.content else None)
        amt = int(pr.accepts[0].amount)
        if best is None or amt < best[2]:
            best = (str(r.request.url), pr, amt)
        if amt <= TARGET_ATOMIC:
            break
    return best


async def mcp_paid_call(base: str, client: x402Client, dry_run: bool) -> tuple[str, int | None, str]:
    """Exercise the hosted MCP server at /mcp: quote web_search, pay if the cheapest arm comes up."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    from x402.mcp.client import x402MCPSession

    async with streamable_http_client(base.rstrip("/") + "/mcp") as (r, w, *_):
        async with ClientSession(r, w) as s:
            await s.initialize()
            amt = None
            for i in range(MAX_TRIES):
                q = f"fairtoll keepalive {int(time.time())}-{i}"
                res = await s.call_tool("web_search", {"query": q, "count": 3})
                sc = res.structured_content or {}
                acc = (sc.get("accepts") or [{}])[0]
                amt = int(acc.get("amount", 0)) if acc.get("amount") else None
                if amt is not None and amt <= TARGET_ATOMIC:
                    break
            if dry_run or amt is None:
                return ("/mcp web_search", amt, "dry-run" if dry_run else "error: no quote")
            paid = x402MCPSession(s, client, auto_payment=True)
            out = await paid.call_tool("web_search", {"query": q, "count": 3})
            ok = getattr(out, "payment_made", False) and not getattr(getattr(out, "result", out), "is_error", False)
            return ("/mcp web_search", amt, "http 200" if ok else f"error: {str(out)[:120]}")


async def main(base: str, keyfile: str, dry_run: bool):
    key = open(keyfile).read().strip()
    client = x402Client()
    client.register("eip155:*", ExactEvmScheme(signer=EthAccountSigner(Account.from_key(key))))
    http = x402HTTPClient(client)
    results = []
    try:
        results.append(await mcp_paid_call(base, client, dry_run))
    except Exception as e:
        results.append(("/mcp web_search", None, f"error: {e}"))
    async with httpx.AsyncClient(timeout=60) as s:
        for path, params in ENDPOINTS.items():
            try:
                full_url, pr, amt = await cheapest_quote(s, http, base.rstrip("/") + path, params)
                if dry_run:
                    results.append((path, amt, "dry-run"))
                    continue
                payload = await client.create_payment_payload(pr)
                r2 = await s.get(full_url, headers=http.encode_payment_signature_header(payload))
                results.append((path, amt, f"http {r2.status_code}"))
            except Exception as e:  # keep going; one failure must not block the others
                results.append((path, None, f"error: {e}"))
    total = sum(a for _, a, st in results if a and st.startswith("http 200")) / 1e6
    for path, amt, st in results:
        print(f"{path:14s} amount={amt} {st}")
    print(f"keepalive done: paid ${total:.3f} across {sum(1 for _,_,st in results if st.startswith('http 200'))} calls")


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    asyncio.run(main(args[0], args[1], "--dry-run" in sys.argv))
