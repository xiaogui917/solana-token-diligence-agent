# Architecture

## Overview

The Solana Token Diligence Agent is a Python 3.10+ standard-library-only application (`urllib`, `json`, `http.server`, `html`, `statistics`, `argparse`, `datetime`, `hashlib`). It collects multi-source CoinGecko market/on-chain data alongside an independent Solana JSON-RPC mint inspection, computes deterministic risk sub-scores exclusively from observed data, and renders traceable Markdown and self-contained HTML reports.

## Data Flow

```
  Input: Ticker (e.g. BONK) or Solana Mint Address (base58, 32-44 chars)
         │
         ▼
  ┌──────────────────────────┐
  │   diligence/resolve.py   │  validate base58 OR query /search + /coins/{id}
  │                          │  fallback: /onchain/search/pools?network=solana
  └────────────┬─────────────┘
               │ (mint, coin_id)
               ▼
  ┌──────────────────────────┐       ┌──────────────────────────────┐
  │    diligence/client.py   │       │    diligence/solana_rpc.py   │
  │  Disk cache (.cache/,    │       │  JSON-RPC: getAccountInfo,   │
  │  120s TTL), 429 retry,   │       │  getTokenSupply, getSlot     │
  │  SourceLog [S1..Sn]      │       │  Appends RPC entries to Log  │
  └────────────┬─────────────┘       └──────────────┬───────────────┘
               │                                    │
               └──────────────────┬─────────────────┘
                                  ▼
                      ┌───────────────────────┐
                      │  diligence/analyze.py │
                      │  Bundle assembly +    │
                      │  5-pillar risk score  │
                      │  + RPC cross-check    │
                      └───────────┬───────────┘
                                  │ AnalysisResult
                    ┌─────────────┴─────────────┐
                    ▼                           ▼
        ┌───────────────────────┐   ┌───────────────────────┐
        │  diligence/report.py  │   │   diligence/web.py    │
        │  render_markdown()    │   │   stdlib http.server  │
        │  render_html() + SVG  │   │   /, /memo, /compare, │
        │  HTML escaping        │   │   /health             │
        └───────────────────────┘   └───────────────────────┘
```

## CoinGecko & Solana Endpoints

| Ref Purpose | Endpoint | Used For |
|---|---|---|
| Health & quota | `GET /ping`, `GET /key` | API connectivity and key plan/credit check (`ping` command) |
| Token resolution | `GET /search?query={q}` | Ticker/name to `coin_id` lookup |
| Coin metadata & market | `GET /coins/{id}?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` | Solana platform mint address, market cap rank, categories, image, 24h/7d/30d metrics |
| Category mapping | `GET /coins/categories/list` | Maps `coin.categories` display names to `category_id` |
| Category comparables | `GET /coins/markets?vs_currency=usd&category={category_id}&order=market_cap_desc&per_page=10&page=1` | Same-category peer table (price, market cap, 24h change) |
| On-chain token + pools | `GET /onchain/networks/solana/tokens/{address}?include=top_pools` | Price, FDV, supply, total reserve, 24h volume, top pools |
| On-chain token info | `GET /onchain/networks/solana/tokens/{address}/info` | `gt_score`, `gt_verified`, holder distribution, authorities, honeypot flag, dev %, socials |
| Top holders | `GET /onchain/networks/solana/tokens/{address}/top_holders` | Top-10 holder table with labels, balances, percentages, USD values |
| Holder trend | `GET /onchain/networks/solana/tokens/{address}/holders_chart?days=30` | 30-day holder count start/end and delta |
| OHLCV history | `GET /onchain/networks/solana/tokens/{address}/ohlcv/day?limit=30` | 30d realized volatility, max drawdown, 30d change, SVG price chart |
| Pool directory | `GET /onchain/networks/solana/tokens/{address}/pools?page=1` | DEX reserves, 24h volume, buy/sell counts, pool creation age |
| Pool search fallback | `GET /onchain/search/pools?query={q}&network=solana` | Ticker fallback if `/search` + `/coins/{id}` yields no Solana mint |
| Simple token price | `GET /onchain/simple/networks/solana/token_price/{address}?include_24hr_price_change=true` | Fallback spot price and 24h change |
| Independent RPC check | `POST {SOLANA_RPC_URL}` (`getAccountInfo`, `getTokenSupply`, `getSlot`) | On-chain `mintAuthority`, `freezeAuthority`, raw supply, decimals, slot |

## Risk Scoring Methodology

Each of the five sub-scores is computed on `[0, 100]` (`100` = lowest risk) solely from available inputs. If core inputs for a sub-score are absent, that sub-score is reported as `"insufficient data"` and excluded from the composite average.

1. **Liquidity (0-100)**:
   - Total pool reserve USD (log-scaled `$5k -> 5` to `$50M+ -> 100`, weight `0.45`)
   - Reserve / market-cap ratio (`<=0.05% -> 10` up to `>=10% -> 100`, weight `0.35`)
   - Top-pool concentration share (`100%` single pool -> `15`, `<=35%` -> `95`, weight `0.20`)
2. **Holder Concentration (0-100)**:
   - Top-10 holder share (`<=15% -> 95` down to `>=90% -> 5`, weight `0.75` when trend present else `1.00`)
   - 30d holder count trend (`<=-15% -> 20` up to `>=+15% -> 95`, weight `0.25` when present)
3. **Market Stability (0-100)** (requires >= 5 OHLCV daily candles):
   - Annualized realized volatility (`stdev(log(close[t]/close[t-1])) * sqrt(365)`, `<=30% -> 95` down to `>=250% -> 10`, weight `0.45`)
   - 30d maximum peak-to-trough drawdown (`<=10% -> 95` down to `>=75% -> 10`, weight `0.35`)
   - 24h turnover (`volume_24h / market_cap`, healthy range `3%-40% -> 90`, `<0.2% -> 30`, `>150% -> 45`, weight `0.20`)
4. **Security Flags (0-100)**:
   - Mint authority (`revoked -> 100`, `active -> 20`, weight `0.30`)
   - Freeze authority (`revoked -> 100`, `active -> 20`, weight `0.25`)
   - Honeypot flag (`"no" -> 100`, `"unknown" -> 65`, `"yes" -> 0`, weight `0.15`)
   - GeckoTerminal `gt_score` (`0..100`, weight `0.20`)
   - Developer holding % (`<=1% -> 95` down to `>15% -> 15`, weight `0.10`)
   - Cross-check discrepancy penalty: `-15` points if Solana RPC and CoinGecko disagree on mint or freeze authority
5. **Maturity & Presence (0-100)**:
   - Oldest pool age in days (`>=730d -> 100`, `365d -> 85`, `180d -> 70`, `90d -> 55`, `30d -> 35`, `<7d -> 10`, weight `0.30`)
   - Pool count (`>=20 -> 95`, `10 -> 80`, `5 -> 65`, `2 -> 45`, `1 -> 25`, weight `0.20`)
   - CoinGecko market cap rank (`<=50 -> 100`, `<=150 -> 85`, `<=300 -> 70`, `<=600 -> 55`, `<=1500 -> 35`, `>1500 -> 20`, weight `0.25`)
   - `gt_verified` (`True -> 100`, `False -> 40`, weight `0.10`)
   - Website/social channels count (`3/3 -> 95`, `2/3 -> 75`, `1/3 -> 50`, `0/3 -> 20`, weight `0.15`)

**Composite Score & Verdict Bands**:
- `Composite = mean(available sub-scores)`
- `>= 75.0`: `Lower risk`
- `55.0 - 74.9`: `Moderate`
- `35.0 - 54.9`: `Elevated`
- `< 35.0`: `High`
