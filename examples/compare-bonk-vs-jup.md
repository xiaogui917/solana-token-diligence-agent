# Token Diligence Comparison: BONK vs JUP

_Data provided by [CoinGecko](https://www.coingecko.com) · On-chain data provided by [GeckoTerminal](https://www.geckoterminal.com)_

| Dimension | Bonk (BONK) | Jupiter (JUP) |
|---|---|---|
| Mint Address | [`DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`](https://solscan.io/token/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263) | [`JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN`](https://solscan.io/token/JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN) |
| CoinGecko Rank | #164 [S5] | #79 [S19] |
| Spot Price | $0.0000017873 [S6] | $0.202554 [S20] |
| 24h Change | +3.49% [S5] | +11.60% [S19] |
| Market Cap | $157.27M [S6] | $672.35M [S20] |
| FDV | $157.27M [S6] | $1.39B [S20] |
| 24h Volume | $658,503.62 [S6] | $6.00M [S20] |
| DEX Pool Reserve | $1.30M [S6] | $3.07M [S20] |
| Reserve / MCap | 0.82% | 0.46% |
| Top-Pool Share | 25.43% | 44.31% |
| Top-10 Holder Share | 40.78% [S7] | 64.67% [S21] |
| Total Holders | 1,015,163 [S7] | 825,122 [S21] |
| 30d Holder Trend | -1.14% [S9] | -0.49% [S23] |
| Annualized Volatility | 106.30% [S10] | 119.93% [S24] |
| Max Drawdown | 39.83% [S10] | 27.38% [S24] |
| Mint Authority Cross-Check | AGREE | AGREE |
| Freeze Authority Cross-Check | AGREE | AGREE |
| GeckoTerminal gt\_score | 75.58/100 [S7] | 89.61/100 [S21] |
| Composite Score & Verdict | Moderate (71.2/100, based on 5/5 pillars) | Moderate (68.9/100, based on 5/5 pillars) |
| Liquidity Sub-Score | 64.4/100 | 62.5/100 |
| Holder Concentration Sub-Score | 59.3/100 | 38.5/100 |
| Market Stability Sub-Score | 48.5/100 | 56.9/100 |
| Security Flags Sub-Score | 89.4/100 | 92.2/100 |
| Maturity & Presence Sub-Score | 94.2/100 | 94.2/100 |

## Source appendix

| Key | Source | Endpoint | HTTP Status | Fetched At (UTC) | Notes |
|---|---|---|---|---|---|
| S1 | CoinGecko | `/search?query=BONK` | 200 | `2026-12-06T10:53:12Z` | cache hit |
| S2 | CoinGecko | `/coins/bonk?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` | 200 | `2026-12-06T10:53:14Z` | cache hit |
| S3 | CoinGecko | `/coins/bonk-on-base?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` | 200 | `2026-12-06T10:53:16Z` | cache hit |
| S4 | CoinGecko | `/coins/bonk-on-eth?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` | 200 | `2026-12-06T10:53:18Z` | cache hit |
| S5 | CoinGecko | `/coins/based-bonk?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` | 200 | `2026-12-06T10:53:19Z` | cache hit |
| S6 | CoinGecko | `/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263?include=top_pools` | 200 | `2026-12-06T10:53:21Z` | cache hit |
| S7 | CoinGecko | `/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/info` | 200 | `2026-12-06T10:53:23Z` | cache hit |
| S8 | CoinGecko | `/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/top_holders` | 200 | `2026-12-06T10:53:24Z` | cache hit |
| S9 | CoinGecko | `/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/holders_chart?days=30` | 200 | `2026-12-06T10:53:26Z` | cache hit |
| S10 | CoinGecko | `/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/ohlcv/day?limit=30` | 200 | `2026-12-06T10:53:28Z` | cache hit |
| S11 | CoinGecko | `/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/pools?page=1` | 200 | `2026-12-06T10:53:29Z` | cache hit |
| S12 | CoinGecko | `/coins/categories/list` | 200 | `2026-12-06T10:53:31Z` | cache hit |
| S13 | CoinGecko | `/coins/markets?vs_currency=usd&category=solana-meme-coins&order=market_cap_desc&per_page=10&page=1` | 200 | `2026-12-06T10:53:33Z` | cache hit |
| S14 | Solana RPC | `RPC POST getAccountInfo` | 200 | `2026-12-06T10:54:03Z` | live |
| S15 | Solana RPC | `RPC POST getTokenSupply` | 200 | `2026-12-06T10:54:04Z` | live |
| S16 | Solana RPC | `RPC POST getSlot` | 200 | `2026-12-06T10:54:06Z` | live |
| S17 | CoinGecko | `/search?query=JUP` | 200 | `2026-12-06T10:53:38Z` | cache hit |
| S18 | CoinGecko | `/coins/jupiter-exchange-solana?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` | 200 | `2026-12-06T10:53:39Z` | cache hit |
| S19 | CoinGecko | `/coins/jupiter?localization=false&tickers=false&market_data=true&community_data=false&developer_data=false` | 200 | `2026-12-06T10:53:41Z` | cache hit |
| S20 | CoinGecko | `/onchain/networks/solana/tokens/JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN?include=top_pools` | 200 | `2026-12-06T10:53:43Z` | cache hit |
| S21 | CoinGecko | `/onchain/networks/solana/tokens/JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN/info` | 200 | `2026-12-06T10:53:45Z` | cache hit |
| S22 | CoinGecko | `/onchain/networks/solana/tokens/JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN/top_holders` | 200 | `2026-12-06T10:53:46Z` | cache hit |
| S23 | CoinGecko | `/onchain/networks/solana/tokens/JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN/holders_chart?days=30` | 200 | `2026-12-06T10:53:48Z` | cache hit |
| S24 | CoinGecko | `/onchain/networks/solana/tokens/JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN/ohlcv/day?limit=30` | 200 | `2026-12-06T10:53:50Z` | cache hit |
| S25 | CoinGecko | `/onchain/networks/solana/tokens/JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN/pools?page=1` | 200 | `2026-12-06T10:53:52Z` | cache hit |
| S26 | CoinGecko | `/coins/categories/list` | 200 | `2026-12-06T10:53:31Z` | cache hit |
| S27 | CoinGecko | `/coins/markets?vs_currency=usd&category=decentralized-exchange&order=market_cap_desc&per_page=10&page=1` | 200 | `2026-12-06T10:53:53Z` | cache hit |
| S28 | Solana RPC | `RPC POST getAccountInfo` | 200 | `2026-12-06T10:54:06Z` | live |
| S29 | Solana RPC | `RPC POST getTokenSupply` | 200 | `2026-12-06T10:54:08Z` | live |
| S30 | Solana RPC | `RPC POST getSlot` | 200 | `2026-12-06T10:54:09Z` | live |

## Sources & attribution

- [Data provided by CoinGecko](https://www.coingecko.com)
- [On-chain data provided by GeckoTerminal](https://www.geckoterminal.com)
- [Powered by CoinGecko API](https://www.coingecko.com/en/api/)

_Research aid only, not financial advice._
