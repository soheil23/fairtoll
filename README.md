# fairtoll

Pay-per-call public data for AI agents, priced per request over x402.
A research deployment: every price quote and every buy/no-buy decision is logged
(`app/log.py`). Pricing policy lives in `app/pricing.py`; the forest pricing agent
plugs in there.

## Run (testnet)
```
cp .env.example .env            # set FAIRTOLL_PAY_TO
./run.sh                        # http://localhost:8402
curl -i "http://localhost:8402/v1/weather?lat=41.31&lon=-72.92"   # -> 402 with price
```
Venv: `~/.venvs/fairtoll` (kept out of Dropbox).

## Endpoints
- `GET /v1/weather?lat&lon` (Open-Meteo)
- `GET /v1/wiki?title&lang` (Wikipedia)
- `GET /v1/arxiv?q&max_results` (arXiv)
- `GET /v1/search?q&count` (Brave; only with BRAVE_API_KEY)

## Pay as a client
```
python scripts/gen_wallet.py data/buyer.key      # fund with test USDC on Base Sepolia
python scripts/pay_test.py "http://localhost:8402/v1/wiki?title=Yale_University" data/buyer.key
```

## Going to mainnet / Bazaar
1. Buy the domain, deploy behind HTTPS, set `FAIRTOLL_BASE_URL`.
2. Create a Coinbase Developer Platform project; set `CDP_API_KEY_ID/SECRET`; switch
   facilitator to CDP and network to `eip155:8453`. The Bazaar indexes an endpoint after
   its first paid call settles through the CDP facilitator; no form.
3. Validate each route first (no key needed):
   `curl -X POST https://api.cdp.coinbase.com/platform/v2/x402/validate -H 'Content-Type: application/json' -d '{"resource":"https://api.fairtoll.dev/v1/wiki","method":"GET"}'`
   Want `valid: true`, `simulation.outcome: "accepted"`.
4. Add `icon_url` (PNG, public) to routes; keep descriptions < 500 chars, descriptive not instructive.
5. Then: Circle Agent Marketplace submission, MPPScan + mpp.dev PR, MCP server, ClawHub skill.

## Log schema
`data/fairtoll.sqlite`, table `requests`: one row per request to a priced route.
outcome ∈ quoted (402, agent did not pay) | paid | payment_rejected | verify_failed | settle_failed | error.
