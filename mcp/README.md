# fairtoll-mcp

<!-- mcp-name: io.github.soheil23/fairtoll -->

An MCP server that lets an agent buy fairtoll's pay-per-call endpoints (web search, weather, Wikipedia, arXiv) with USDC on Base over x402. No account, no API key: the agent pays per call from a wallet you fund.

## Install (Claude Desktop, Claude Code, Cursor, Codex, any MCP client)

Needs [uv](https://docs.astral.sh/uv/). Add to your MCP config:

```json
{
  "mcpServers": {
    "fairtoll": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/soheil23/fairtoll#subdirectory=mcp", "fairtoll-mcp"],
      "env": {
        "FAIRTOLL_WALLET_KEY": "0x...",
        "FAIRTOLL_MAX_PRICE_USD": "0.05"
      }
    }
  }
}
```

Claude Code: `claude mcp add fairtoll -e FAIRTOLL_WALLET_KEY=0x... -- uvx --from "git+https://github.com/soheil23/fairtoll#subdirectory=mcp" fairtoll-mcp`

## Wallet

```
uvx --from "git+https://github.com/soheil23/fairtoll#subdirectory=mcp" fairtoll-mcp --new-wallet
```

prints an address and a key. Put the key in `FAIRTOLL_WALLET_KEY` and send a little USDC on Base mainnet to the address. Fifty cents is a few hundred calls. The `wallet_status` tool shows the balance.

## Tools

| Tool | What it buys |
|---|---|
| `web_search(query, count, max_price_usd)` | Google results: title, url, snippet |
| `weather(lat, lon, max_price_usd)` | current conditions + 24h forecast |
| `wiki(title, lang, max_price_usd)` | plain-text Wikipedia summary |
| `arxiv_search(query, max_results, max_price_usd)` | arXiv papers |
| `fairtoll_quote(endpoint, params)` | the current price, no payment |
| `wallet_status()` | address to fund, USDC balance, default max price |

Every result carries `price_usd` and the settlement `tx`. If a quote is above `max_price_usd` (default `FAIRTOLL_MAX_PRICE_USD`, 0.05), the tool returns `status: declined` with the quote instead of paying; the agent can retry with a higher limit or ask for a new quote. Prices are drawn at random per request from a small grid between $0.001 and $0.25; that is the pricing experiment the endpoints exist for, and declined quotes are as informative as paid ones.

## Hosted alternative

If your agent framework already speaks x402 over MCP (for example `@x402/mcp` or Python's `x402.mcp`), skip the install: connect to `https://api.fairtoll.dev/mcp` over streamable HTTP. The same tools are there, and the payment travels inside the tool call.

## Publishing (maintainer notes)

Official MCP registry: the package must exist on PyPI first (`uv build && uv publish` from `mcp/` with a PyPI token), then `mcp-publisher login github && mcp-publisher publish` with `server.json`. Smithery and PulseMCP ingest from the registry; Glama indexes the GitHub repo. The `mcp-name` marker at the top of this file is the registry's ownership check.
