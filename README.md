# fairtoll

## Pay an API for one call, from Python, in 20 lines

fairtoll is a small set of pay-per-call data endpoints for AI agents at `api.fairtoll.dev`. Each call costs between a tenth of a cent and a quarter, depending on the endpoint and the draw, paid in USDC on Base through the x402 protocol. No account, no API key, no subscription: the request carries the payment.

This README shows the whole buyer side. It is also an invitation: the endpoints exist for an academic research project on how to price per-call API access, and every real buyer makes the data better.

### What is for sale

| Endpoint | Returns | Source |
|---|---|---|
| `GET /v1/weather?lat=&lon=` | current conditions and a 24-hour hourly forecast | Open-Meteo |
| `GET /v1/wiki?title=&lang=` | plain-text summary of a Wikipedia article | Wikipedia |
| `GET /v1/arxiv?q=&max_results=` | arXiv search: title, authors, abstract, link | arXiv |
| `GET /v1/search?q=&count=` | web search: title, url, snippet | Google results via Serper |

Yes, all three sources are free. You are paying for a one-call, schema-described, agent-ready version, and for the chance to see x402 work end to end for less than a cent.

### How a paid call works

1. You request the resource. The server answers `402 Payment Required` with a `payment-required` header: price, token, network, and the address to pay.
2. Your client signs a USDC transfer authorization for exactly that amount (EIP-3009, no gas for you) and retries the request with the signature in a header.
3. The server hands the signature to a facilitator, which settles it on Base and returns the data. One round trip, about two seconds.

### The code

You need a wallet with a little USDC on Base mainnet. Fifty cents covers a few hundred calls.

```bash
pip install "x402[httpx,evm]" eth-account httpx
```

```python
import asyncio, sys, httpx
from eth_account import Account
from x402 import x402Client
from x402.http import x402HTTPClient
from x402.mechanisms.evm import EthAccountSigner
from x402.mechanisms.evm.exact import ExactEvmScheme

async def main(url, private_key):
    client = x402Client()
    client.register("eip155:*", ExactEvmScheme(signer=EthAccountSigner(Account.from_key(private_key))))
    http = x402HTTPClient(client)
    async with httpx.AsyncClient(timeout=60) as s:
        r = await s.get(url)                                   # 1. ask; get a 402 with the price
        pr = http.get_payment_required_response(lambda n: r.headers.get(n), r.json())
        print("price:", pr.accepts[0].amount, "USDC atomic units")
        payload = await client.create_payment_payload(pr)     # 2. sign the payment
        r2 = await s.get(url, headers=http.encode_payment_signature_header(payload))  # 3. retry, paid
        print(r2.status_code, r2.text[:300])

asyncio.run(main("https://api.fairtoll.dev/v1/weather?lat=41.31&lon=-72.92", sys.argv[1]))
```

Run it with your private key as the argument. The first response is the 402, the second is the forecast, and the `payment-response` header on the second response carries the settlement transaction hash you can look up on Basescan.

If you would rather not write code: add the [fairtoll MCP server](mcp/README.md) to Claude, Cursor or Codex with one config line and the agent buys these endpoints itself from a wallet you fund, declining any quote above the price limit you set. Agents that already speak x402 over MCP need no install at all: the same tools are hosted at `https://api.fairtoll.dev/mcp` (streamable HTTP, stateless), with the payment carried inside the tool call per the x402 MCP transport spec; an unpaid call returns the price, the paid retry returns the data. The endpoints are also listed in the Coinbase x402 Bazaar, so any agent that browses it can find and pay them without you doing anything.

### Why the price moves

Each request is quoted a price drawn at random from a small grid for that endpoint: $0.001, $0.01, $0.05, $0.10 or $0.25 for the public-data endpoints, and $0.001, $0.003, $0.01 or $0.03 for search. If you retry the same request with payment attached, you get the same quote. This is a pricing experiment, run as academic research on how sellers should price per-call access to AI and data services when the buyers are software agents. A live endpoint with randomized prices produces the one thing public datasets lack: observed demand at more than one price, including prices high enough that some buyers decline. Aggregate results will be published; no individual requests or payer addresses will be.

Search is resold from a paid index. The research question is how a seller should price when it reasons from a wholesaler's cost, so the policy prices search as if each call cost three hundredths of a cent, the bulk rate, below what this deployment pays. The paid volume on search is capped per month and per client; past the cap the endpoint answers 503 or 429 before quoting a price, so no payment is taken. The current month's usage is public at `/status/search`.

Server code, including the pricing hook, is in this repo.

### Notes for sellers

If you want to do the same thing with your own API, the server side is a FastAPI app with the `x402` Python package, a Coinbase Developer Platform key for settlement, and one paid call to get into the Bazaar. The repo README walks through it, including the one bug that cost a day (an IP allowlist that silently rejected IPv6).

Questions and bugs: [GitHub issues](https://github.com/soheil23/fairtoll/issues).

---

## Running your own

Pay-per-call public data for AI agents, priced per request over x402.
A research deployment: every price quote and every buy/no-buy decision is logged
(`app/log.py`). Pricing policy lives in `app/pricing.py`; the forest pricing agent
plugs in there.

### Run (testnet)
```
cp .env.example .env            # set FAIRTOLL_PAY_TO
./run.sh                        # http://localhost:8402
curl -i "http://localhost:8402/v1/weather?lat=41.31&lon=-72.92"   # -> 402 with price
```
Venv: `~/.venvs/fairtoll` (kept out of Dropbox).

### Endpoints
- `GET /v1/weather?lat&lon` (Open-Meteo)
- `GET /v1/wiki?title&lang` (Wikipedia)
- `GET /v1/arxiv?q&max_results` (arXiv)
- `GET /v1/search?q&count` (Serper with SERPER_API_KEY, or Brave with BRAVE_API_KEY)

### Pay as a client
```
python scripts/gen_wallet.py data/buyer.key      # fund with test USDC on Base Sepolia
python scripts/pay_test.py "http://localhost:8402/v1/wiki?title=Yale_University" data/buyer.key
```

### Going to mainnet / Bazaar
1. Buy the domain, deploy behind HTTPS, set `FAIRTOLL_BASE_URL`.
2. Create a Coinbase Developer Platform project; set `CDP_API_KEY_ID/SECRET`; switch
   facilitator to CDP and network to `eip155:8453`. The Bazaar indexes an endpoint after
   its first paid call settles through the CDP facilitator; no form.
3. Validate each route first (no key needed):
   `curl -X POST https://api.cdp.coinbase.com/platform/v2/x402/validate -H 'Content-Type: application/json' -d '{"resource":"https://api.fairtoll.dev/v1/wiki","method":"GET"}'`
   Want `valid: true`, `simulation.outcome: "accepted"`.
4. Add `icon_url` (PNG, public) to routes; keep descriptions < 500 chars, descriptive not instructive.
5. Then: Circle Agent Marketplace submission, MPPScan + mpp.dev PR, MCP server, ClawHub skill.

### Hosted MCP
`/mcp` serves the same four tools over streamable HTTP with x402 inside each tool call (`app/mcp_hosted.py`; spec: coinbase/x402 `specs/transports-v2/mcp.md`). Clients: `@x402/mcp` (TypeScript), `x402.mcp` (Python, `x402MCPSession`), Cloudflare agents. A free `price_grid` tool shows the grids and the assumed marginal cost. Calls are logged with path `/mcp`.

### Log schema
`data/fairtoll.sqlite`, table `requests`: one row per request to a priced route.
outcome ∈ quoted (402, agent did not pay) | paid | payment_rejected | verify_failed | settle_failed | error.
