"""fairtoll: pay-per-call public data for agents, priced per request.

Research deployment. Every request to /v1/* is logged with the query, the
price quoted, and whether the agent paid. See app/log.py for the schema.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import time

from dotenv import load_dotenv

load_dotenv()

from fastapi import FastAPI, Request  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402
from x402 import x402ResourceServer  # noqa: E402
from x402.extensions.bazaar import declare_discovery_extension, OutputConfig  # noqa: E402
from x402.http import HTTPFacilitatorClient  # noqa: E402
from x402.http.middleware.fastapi import payment_middleware  # noqa: E402
from x402.http.types import PaymentOption, RouteConfig  # noqa: E402
from x402.mechanisms.evm.exact import ExactEvmServerScheme  # noqa: E402

from app import guard, log, pricing  # noqa: E402
from app.endpoints.public_data import router  # noqa: E402

NETWORK = os.environ.get("FAIRTOLL_NETWORK", "eip155:84532")
FACILITATOR = os.environ.get("FAIRTOLL_FACILITATOR", "https://x402.org/facilitator")
PAY_TO = os.environ["FAIRTOLL_PAY_TO"]
BASE_URL = os.environ.get("FAIRTOLL_BASE_URL", "http://localhost:8402").rstrip("/")

app = FastAPI(title="fairtoll", version="0.1.0", docs_url="/docs")
app.include_router(router)


@app.get("/")
async def index():
    return {
        "name": "fairtoll",
        "what": "Pay-per-call public data for AI agents. x402 on Base. Prices are per request and may vary.",
        "endpoints": sorted(ROUTES),  # only routes actually enabled
        "network": NETWORK,
        "docs": f"{BASE_URL}/docs",
    }


@app.get("/health")
async def health():
    return {"ok": True, "ts": time.time()}


@app.get("/status/search")
async def search_status():
    """Public, aggregate only: how much of this month's search subsidy is used."""
    return guard.status()


# ---------------------------------------------------------------- pricing hook
def _dynamic_price(ctx):
    """x402 asks for the price; we return what the logging layer already quoted."""
    req: Request = ctx.adapter._request
    q = getattr(req.state, "quote", None)
    if q is None:
        q = pricing.quote(f"{req.method} {req.url.path}")
        req.state.quote = q
    return q.price_str


def _opt() -> PaymentOption:
    return PaymentOption(scheme="exact", pay_to=PAY_TO, price=_dynamic_price, network=NETWORK)


def _route(path: str, description: str, input_example: dict, input_schema: dict, output_example: dict, tags: list[str]) -> RouteConfig:
    return RouteConfig(
        accepts=_opt(),
        resource=f"{BASE_URL}{path}",
        description=description,
        mime_type="application/json",
        service_name="fairtoll",
        tags=tags,
        extensions=declare_discovery_extension(
            input=input_example,
            input_schema={"type": "object", **input_schema},
            output=OutputConfig(example=output_example),
        ),
    )


ROUTES = {
    "GET /v1/weather": _route(
        "/v1/weather",
        "Current weather and 24h hourly forecast for a lat/lon (Open-Meteo).",
        {"lat": 41.31, "lon": -72.92},
        {"properties": {"lat": {"type": "number"}, "lon": {"type": "number"}}, "required": ["lat", "lon"]},
        {"lat": 41.31, "lon": -72.92, "current": {"temperature_2m": 8.1}, "hourly": {"temperature_2m": [8.1]}},
        ["weather", "forecast", "public-data"],
    ),
    "GET /v1/wiki": _route(
        "/v1/wiki",
        "Plain-text summary of a Wikipedia article by title.",
        {"title": "Yale_University", "lang": "en"},
        {"properties": {"title": {"type": "string"}, "lang": {"type": "string"}}, "required": ["title"]},
        {"title": "Yale University", "extract": "Yale University is a private Ivy League research university..."},
        ["wikipedia", "encyclopedia", "public-data"],
    ),
    "GET /v1/arxiv": _route(
        "/v1/arxiv",
        "Search arXiv papers; returns title, authors, abstract, link.",
        {"q": "pay per crawl pricing", "max_results": 5},
        {"properties": {"q": {"type": "string"}, "max_results": {"type": "integer"}}, "required": ["q"]},
        {"query": "pay per crawl pricing", "results": [{"title": "...", "authors": ["..."], "summary": "..."}]},
        ["arxiv", "papers", "research", "public-data"],
    ),
}
if os.environ.get("SERPER_API_KEY") or os.environ.get("BRAVE_API_KEY"):
    ROUTES["GET /v1/search"] = _route(
        "/v1/search",
        "Web search: title, url, snippet for a query (Google results). Priced per request.",
        {"q": "x402 payments", "count": 5},
        {"properties": {"q": {"type": "string"}, "count": {"type": "integer"}}, "required": ["q"]},
        {"query": "x402 payments", "results": [{"title": "...", "url": "https://...", "snippet": "..."}]},
        ["search", "web"],
    )

# ---------------------------------------------------------------- x402 server + hooks
if os.environ.get("FAIRTOLL_FORCE_IPV4", "1") == "1":
    # Force IPv4 for all outbound HTTP. The CDP API key's IP allowlist holds the server's
    # IPv4 address only, and httpx's happy-eyeballs picks the IPv6 route regardless of
    # gai.conf, which made every facilitator call fail with 401 (diagnosed 2026-12-04).
    import httpx  # noqa: E402

    _orig_async_init = httpx.AsyncClient.__init__
    _orig_sync_init = httpx.Client.__init__

    def _async_init_ipv4(self, *a, **kw):
        kw.setdefault("transport", httpx.AsyncHTTPTransport(local_address="0.0.0.0"))
        _orig_async_init(self, *a, **kw)

    def _sync_init_ipv4(self, *a, **kw):
        kw.setdefault("transport", httpx.HTTPTransport(local_address="0.0.0.0"))
        _orig_sync_init(self, *a, **kw)

    httpx.AsyncClient.__init__ = _async_init_ipv4  # type: ignore[method-assign]
    httpx.Client.__init__ = _sync_init_ipv4  # type: ignore[method-assign]

if FACILITATOR.lower() == "cdp":
    # Coinbase facilitator: mainnet settlement + Bazaar indexing. Reads CDP_API_KEY_ID/SECRET.
    from cdp.x402 import create_facilitator_config

    facilitator = HTTPFacilitatorClient(create_facilitator_config())
else:
    facilitator = HTTPFacilitatorClient({"url": FACILITATOR})
server = x402ResourceServer(facilitator)
server.register("eip155:*", ExactEvmServerScheme())


def _req_from_ctx(ctx) -> Request | None:
    try:
        return ctx.transport_context.request.adapter._request
    except AttributeError:
        return None


async def _after_settle(ctx):
    req = _req_from_ctx(ctx)
    if req is None:
        return
    r = ctx.result
    log.update(
        req.state.log_id,
        outcome="paid" if r.success else "settle_failed",
        payer=r.payer,
        tx=r.transaction,
        network=r.network,
        amount_atomic=str(r.amount) if r.amount is not None else None,
    )


async def _on_settle_failure(ctx):
    req = _req_from_ctx(ctx)
    if req is not None:
        log.update(req.state.log_id, outcome="settle_failed")


async def _on_verify_failure(ctx):
    req = _req_from_ctx(ctx)
    if req is not None:
        log.update(req.state.log_id, outcome="verify_failed")


server.on_after_settle(_after_settle)
server.on_settle_failure(_on_settle_failure)
server.on_verify_failure(_on_verify_failure)

x402_mw = payment_middleware(ROUTES, server, sync_facilitator_on_start=True)


def _paid_amount_from_header(request: Request) -> int | None:
    """Atomic USDC amount from an attached x402 v2 payment header, if parseable."""
    h = request.headers.get("payment-signature") or request.headers.get("x-payment")
    if not h:
        return None
    try:
        d = json.loads(base64.b64decode(h + "=" * (-len(h) % 4)))
        return int(d["accepted"]["amount"])
    except Exception:
        return None


@app.middleware("http")
async def fairtoll_middleware(request: Request, call_next):
    """Outer layer: quote a price, log the request, run x402, record the outcome."""
    endpoint = f"{request.method} {request.url.path}"
    if endpoint not in ROUTES:
        return await call_next(request)

    t0 = time.perf_counter()
    query = dict(request.query_params)
    iph = log.ip_hash(request.client.host if request.client else None)
    # Spend / abuse guards on subsidized routes: decided before any price is quoted,
    # so a refused request never carries a settled payment.
    pay_header = request.headers.get("payment-signature") or request.headers.get("x-payment")
    refused = guard.check(endpoint, guard.payer_from_header(pay_header), iph)
    if refused is not None:
        status_code, reason = refused
        log.insert(
            {
                "id": log.new_id(),
                "ts": log.now(),
                "endpoint": endpoint,
                "path": request.url.path,
                "query": log.dumps(query),
                "outcome": f"refused_{reason}",
                "status": status_code,
                "user_agent": request.headers.get("user-agent"),
                "ip_hash": iph,
                "had_payment_header": int(bool(pay_header)),
                "latency_ms": (time.perf_counter() - t0) * 1000,
            }
        )
        return JSONResponse(
            status_code=status_code,
            content={"error": reason, "detail": "paid volume limit reached on this endpoint; try again later"},
            headers={"Retry-After": "3600"},
        )
    # One price per (endpoint, query, client, 10-minute window): the agent's paid
    # retry of the same request gets the same quote it was shown.
    quote_key = hashlib.sha256(
        f"{endpoint}|{log.dumps(query)}|{iph}|{int(time.time() // 600)}".encode()
    ).hexdigest()[:16]
    q = pricing.quote(endpoint, query, seed=quote_key)
    # If a payment is attached, honor the amount the agent is paying as long as it
    # is one of our live arm prices (covers window boundaries and IP changes).
    paid_amount = _paid_amount_from_header(request)
    if paid_amount is not None:
        honored = pricing.quote_for_amount(endpoint, paid_amount)
        if honored is not None:
            q = honored
    request.state.quote = q
    request.state.log_id = log.new_id()
    had_payment = bool(request.headers.get("payment-signature") or request.headers.get("x-payment"))
    log.insert(
        {
            "id": request.state.log_id,
            "ts": log.now(),
            "endpoint": endpoint,
            "path": request.url.path,
            "query": log.dumps(dict(request.query_params)),
            "price_usd": q.price_usd,
            "price_arm": q.arm,
            "quote_key": quote_key,
            "outcome": "quoted",
            "user_agent": request.headers.get("user-agent"),
            "ip_hash": iph,
            "had_payment_header": int(had_payment),
        }
    )
    try:
        response = await x402_mw(request, call_next)
    except Exception:
        log.update(request.state.log_id, outcome="error", latency_ms=(time.perf_counter() - t0) * 1000)
        raise
    fields = {"status": response.status_code, "latency_ms": (time.perf_counter() - t0) * 1000}
    if had_payment and response.status_code == 402:
        # Carried a payment header but was bounced before verify (malformed, wrong
        # network, stale quote...). Hooks set verify_failed/settle_failed when they fire;
        # this catches the cases where they don't.
        log.update_if_outcome(request.state.log_id, "quoted", outcome="payment_rejected", **fields)
    else:
        log.update(request.state.log_id, **fields)
    return response


# ---------------------------------------------------------------- hosted MCP at /mcp
# Same four endpoints as MCP tools, each tool call paid over x402 inside the MCP message
# (see app/mcp_hosted.py). Stateless streamable HTTP, JSON responses, no session needed.
from contextlib import asynccontextmanager  # noqa: E402

from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

from app import mcp_hosted  # noqa: E402

mcp_hosted.configure(server, PAY_TO, NETWORK)
_mcp_asgi = mcp_hosted.mcp.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)
app.mount("/mcp", _mcp_asgi)

_prev_lifespan = app.router.lifespan_context


@asynccontextmanager
async def _lifespan_with_mcp(app_):
    async with _prev_lifespan(app_) as state:
        async with mcp_hosted.mcp.session_manager.run():
            yield state


app.router.lifespan_context = _lifespan_with_mcp
