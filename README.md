# Solana Token Diligence Agent

Grounded, source-traceable due-diligence memos and two-token comparisons for Solana tokens — built with Python 3.10+ standard library only, CoinGecko & GeckoTerminal APIs, and independent Solana JSON-RPC verification.

**Demo video (2:47):** https://youtu.be/4kWgdwtKf_4

## Screenshots

Real live runs (BONK/JUP, 2026-12-06). Full sample outputs are in [`examples/`](examples/).

![BONK diligence memo — verdict and five risk pillars](docs/screenshots/memo-bonk.png)

![Local web UI](docs/screenshots/web-ui.png)

![BONK vs JUP comparison](docs/screenshots/compare.png)

## Quickstart

Requires **Python 3.10+** (zero third-party `pip` dependencies).

```bash
git clone https://github.com/xiaogui917/solana-token-diligence-agent.git && cd solana-token-diligence-agent
cp .env.example .env
# Edit .env to set COINGECKO_API_KEY (auto-loaded from cwd if present; existing env vars win)
# Or load into your shell: set -a; source .env; set +a
export COINGECKO_API_KEY="your_coingecko_api_key_here"
python3 -m diligence demo
python3 -m diligence memo BONK
python3 -m diligence serve --port 8765
```

Additional commands:

```bash
python3 -m diligence ping
python3 -m diligence memo DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
python3 -m diligence compare BONK JUP
```

Environment variables:
- `COINGECKO_API_KEY`: required for live commands (`memo`, `compare`, `ping`). Never needed for `demo` or unit tests.
- `COINGECKO_PLAN`: `pro` (default, `https://pro-api.coingecko.com/api/v3`, `x-cg-pro-api-key`) or `demo` (`https://api.coingecko.com/api/v3`, `x-cg-demo-api-key`).
- `SOLANA_RPC_URL`: optional JSON-RPC endpoint (default `https://api.mainnet-beta.solana.com`).

## How CoinGecko API Is Used

Every numeric claim in a generated memo cites `[S#]` keys mapped to a Source Appendix table recording exact endpoint path, HTTP status, and UTC `fetched_at` timestamp (120s disk cache in `.cache/`, bypass with `--no-cache`, single retry on HTTP 429 honoring `Retry-After` up to 10s, HTTP 5xx, and transient network errors with 2s default backoff).

| Purpose | Endpoint |
|---|---|
| Connectivity & quota | `GET /ping`, `GET /key` |
| Ticker search | `GET /search?query={q}` |
| Coin metadata, rank & categories | `GET /coins/{id}?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` |
| Category name-to-ID map | `GET /coins/categories/list` (fallback: `GET /coins/categories`) |
| Category comparables | `GET /coins/markets?vs_currency=usd&category={category_id}&order=market_cap_desc&per_page=10&page=1` |
| On-chain token + top pools | `GET /onchain/networks/solana/tokens/{address}?include=top_pools` |
| On-chain security, socials & distribution | `GET /onchain/networks/solana/tokens/{address}/info` |
| Top wallet holders | `GET /onchain/networks/solana/tokens/{address}/top_holders` |
| 30-day holder count series | `GET /onchain/networks/solana/tokens/{address}/holders_chart?days=30` |
| Daily / 4h OHLCV candles | `GET /onchain/networks/solana/tokens/{address}/ohlcv/day?limit=30` (fallback: `/ohlcv/hour?aggregate=4&limit=42`) |
| Pool directory & DEX reserves | `GET /onchain/networks/solana/tokens/{address}/pools?page=1` |
| Long-tail pool search fallback | `GET /onchain/search/pools?query={q}&network=solana` |
| Spot price fallback | `GET /onchain/simple/networks/solana/token_price/{address}?include_24hr_price_change=true` |

## How Solana Is Used

1. **Solana On-Chain Market Data (`network=solana`)**: Resolves any ticker or base58 mint address (`32-44` chars) into GeckoTerminal Solana pool reserves, 24h buy/sell order flow, pool ages, OHLCV volatility, top holders, and 30d holder growth.
2. **Independent Solana JSON-RPC Cross-Check**: Queries `SOLANA_RPC_URL` (`getAccountInfo` with `jsonParsed`, `getTokenSupply`, and `getSlot`) directly against Solana mainnet to inspect `mintAuthority`, `freezeAuthority`, program owner, decimals, and raw supply. The report displays an explicit cross-check table (`AGREE` / `DISAGREE` / `RPC unavailable` / `CoinGecko unavailable`) comparing CoinGecko `/info` metadata against live on-chain mint state.
3. **Direct Solscan Links**: Every token mint, top holder address, and liquidity pool links directly to `https://solscan.io/token/{mint}` or `https://solscan.io/account/{address}`.

## Scoring Methodology

The agent scores five pillars from `0` to `100` (`100` = lowest risk) strictly from observed data. If core inputs for a pillar are missing, that pillar is marked `"insufficient data"` and excluded from the composite mean (never defaulted to a synthetic number):

1. **Liquidity**: Total DEX reserve USD, reserve-to-market-cap ratio, and top-pool reserve concentration share.
2. **Holder Concentration**: Top-10 holder supply percentage (from `/info` distribution or `/top_holders` sum) and 30d holder-count trend.
3. **Market Stability**: Annualized realized volatility (`stdev` of OHLCV log returns × `sqrt(365)`), maximum peak-to-trough drawdown, and 24h volume / market-cap turnover.
4. **Security Flags**: Effective mint & freeze authorities, honeypot status, `gt_score`, developer holding percentage, and a `-15` point penalty if CoinGecko and Solana RPC disagree on authority status.
5. **Maturity & Presence**: Oldest pool age in days, number of active DEX pools, CoinGecko market cap rank, `gt_verified`, and website/social presence.

**Verdict Bands** (composite = mean of available sub-scores; requires `>= 3/5` scored pillars, otherwise `Insufficient data`):
- `>= 75`: **Lower risk**
- `55 - 74.9`: **Moderate**
- `35 - 54.9`: **Elevated**
- `< 35`: **High**

## Project Structure

```text
solana-token-diligence-agent/
  diligence/
    __init__.py      Package metadata
    __main__.py      `python3 -m diligence` entrypoint
    client.py        CoinGecko REST client, 120s cache, 429/5xx/network retry, SourceLog
    solana_rpc.py    Solana JSON-RPC client (getAccountInfo, getTokenSupply, getSlot)
    resolve.py       Base58 validator and ticker/mint resolution
    analyze.py       Data bundler, RPC cross-check, and 5-pillar scoring engine
    report.py        Markdown and self-contained HTML (+ inline SVG) renderers
    web.py           Stdlib http.server web UI (/, /memo, /compare, /health)
    cli.py           argparse CLI (memo, compare, serve, demo, ping)
  fixtures/          Clearly labeled offline fixture bundles for demo/tests
  tests/             Stdlib unittest suite (test_analyze.py, test_resolve.py)
  docs/              ARCHITECTURE.md
  examples/          Sample output notes
```

## What Was Built During the Hackathon (from 1 Dec 2026)

From 1 Dec 2026 onward, we built the entire Solana Token Diligence Agent from scratch using zero external packages: the cached and rate-limit-resilient CoinGecko REST client (`diligence/client.py`), base58 + pool-fallback resolver (`diligence/resolve.py`), independent Solana JSON-RPC mint verifier (`diligence/solana_rpc.py`), deterministic 5-pillar scoring and volatility analytics engine (`diligence/analyze.py`), Markdown-escaped (escaping syntax characters/newlines and restricting links to `http(s)`) and HTML-escaped self-contained SVG report/compare renderers (`diligence/report.py`), local web server (`diligence/web.py`), CLI (`diligence/cli.py`), synthetic offline fixtures, and the offline `unittest` suite.

## Limitations & Honesty Notes

- **Zero fabricated numbers**: Missing API fields or 404 endpoints are always rendered explicitly as `Not available from CoinGecko API` (and excluded from composite scoring if a pillar lacks core inputs).
- **Partial-data resilience**: HTTP 404s, RPC timeouts, or missing `/coins/{id}` mappings degrade gracefully to partial memos rather than crashing.
- **Research aid only**: Risk scores are heuristic, deterministic summaries of public market/on-chain telemetry, not financial advice or a smart-contract audit.

## Attribution

- [Data provided by CoinGecko](https://www.coingecko.com)
- [On-chain data provided by GeckoTerminal](https://www.geckoterminal.com)
- [Powered by CoinGecko API](https://www.coingecko.com/en/api/)

## License

MIT License — see [LICENSE](LICENSE).
