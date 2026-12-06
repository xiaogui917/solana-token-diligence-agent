# Examples

Live sample outputs generated 2026-12-06 with a real CoinGecko Analyst key + Solana mainnet RPC
(each memo's Source Appendix records the exact endpoints, HTTP statuses and fetch timestamps):

- `bonk-memo.md` / `bonk-memo.html` — Bonk (BONK), verdict Moderate 71.2/100 (5/5 pillars), peers: Solana Meme
- `jup-memo.md` / `jup-memo.html` — Jupiter (JUP), verdict Moderate 68.9/100 (5/5 pillars), peers: Decentralized Exchange (DEX)
- `compare-bonk-vs-jup.md` / `compare-bonk-vs-jup.html` — side-by-side comparison

Regenerate them yourself:

```bash
export COINGECKO_API_KEY=<your key>
python3 -m diligence memo BONK --out examples
python3 -m diligence memo JUP --out examples
python3 -m diligence compare BONK JUP --out examples
```

No key handy? `python3 -m diligence demo` builds equivalent memos offline from the labeled fixture
bundles in `../fixtures/` into `out/demo/`.
