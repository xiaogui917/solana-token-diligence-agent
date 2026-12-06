"""Offline unit tests for risk scoring, missing-data handling, and report rendering."""

from __future__ import annotations

import copy
import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from diligence.analyze import (
    NOT_AVAILABLE,
    TokenBundle,
    _compare_authority,
    _select_category_id,
    analyze_bundle,
    fetch_token_bundle,
    load_bundle_from_fixture,
    verdict_band_for_score,
)
from diligence.cli import _print_summary
from diligence.client import ApiAuthError, ApiResult, SourceLog
from diligence.report import (
    render_compare_html,
    render_compare_markdown,
    render_html,
    render_markdown,
)
from diligence.solana_rpc import RpcMintInfo, SolanaRpcClient, parse_rpc_bundle_dict


FIXTURES_DIR = Path(__file__).resolve().parent.parent / "fixtures"


class TestScoringAndReports(unittest.TestCase):
    def test_verdict_bands(self) -> None:
        self.assertEqual(verdict_band_for_score(None), "Insufficient data")
        self.assertEqual(verdict_band_for_score(90.0), "Lower risk")
        self.assertEqual(verdict_band_for_score(75.0), "Lower risk")
        self.assertEqual(verdict_band_for_score(74.9), "Moderate")
        self.assertEqual(verdict_band_for_score(55.0), "Moderate")
        self.assertEqual(verdict_band_for_score(54.9), "Elevated")
        self.assertEqual(verdict_band_for_score(35.0), "Elevated")
        self.assertEqual(verdict_band_for_score(34.9), "High")
        self.assertEqual(verdict_band_for_score(0.0), "High")

    def test_bonk_fixture_full_analysis_and_markdown_attribution(self) -> None:
        bundle, log = load_bundle_from_fixture(FIXTURES_DIR / "bonk_bundle.json")
        res = analyze_bundle(bundle, log)

        self.assertEqual(res.symbol, "BONK")
        self.assertIsNotNone(res.composite_score)
        self.assertIn(res.verdict_band, {"Lower risk", "Moderate", "Elevated", "High"})
        self.assertEqual(len(res.subscores), 5)
        for sub in res.subscores:
            self.assertEqual(sub.status, "scored")
            self.assertIsNotNone(sub.score)

        self.assertEqual(res.cross_check.mint_status, "AGREE")
        self.assertEqual(res.cross_check.freeze_status, "AGREE")
        self.assertGreaterEqual(len(res.pools), 4)
        self.assertEqual(len(res.top_holders), 10)
        self.assertGreater(len(res.comparables), 0)

        md = render_markdown(res)
        self.assertIn("Data provided by CoinGecko", md)
        self.assertIn("On-chain data provided by GeckoTerminal", md)
        self.assertIn("Powered by CoinGecko API", md)
        self.assertIn("## Source appendix", md)
        self.assertIn("## Sources & attribution", md)
        self.assertIn("[S1]", md)
        self.assertIn("Research aid only, not financial advice.", md)

    def test_sol_fixture_omitted_holders_chart_shows_not_available(self) -> None:
        bundle, log = load_bundle_from_fixture(FIXTURES_DIR / "sol_bundle.json")
        res = analyze_bundle(bundle, log)

        self.assertIsNone(res.holder_trend_pct)
        self.assertEqual(res.holders_chart, [])
        # Holder concentration still scores from top_10 %, while noting missing trend
        hold_sub = next(s for s in res.subscores if s.key == "holder_concentration")
        self.assertEqual(hold_sub.status, "scored")

        md = render_markdown(res)
        self.assertIn(NOT_AVAILABLE, md)
        self.assertIn("Data provided by CoinGecko", md)
        self.assertIn("On-chain data provided by GeckoTerminal", md)
        self.assertIn("## Source appendix", md)

    def test_missing_data_marks_insufficient_and_excludes_from_composite(self) -> None:
        log = SourceLog()
        e = log.record("CoinGecko", "/onchain/networks/solana/tokens/TestMint", 200, "2026-12-06T08:00:00Z")
        bundle = TokenBundle(
            query="TEST",
            mint="11111111111111111111111111111111",
            token_payload={
                "data": {
                    "attributes": {
                        "name": "Partial Token",
                        "symbol": "PART",
                        "price_usd": "1.0",
                        "total_reserve_in_usd": "500000.0",
                    }
                }
            },
            token_ref=e.key,
            rpc_info=RpcMintInfo(available=False, mint="11111111111111111111111111111111", error="offline"),
        )
        res = analyze_bundle(bundle, log)
        by_key = {s.key: s for s in res.subscores}

        self.assertEqual(by_key["liquidity"].status, "scored")
        self.assertIsNotNone(by_key["liquidity"].score)
        for missing_key in ("holder_concentration", "market_stability", "security_flags", "maturity_presence"):
            self.assertEqual(by_key[missing_key].status, "insufficient data")
            self.assertIsNone(by_key[missing_key].score)

        # Composite must equal the sole available sub-score (never averaged with 0)
        self.assertEqual(res.composite_score, by_key["liquidity"].score)

        # Completely empty bundle -> Insufficient data
        empty_log = SourceLog()
        empty_bundle = TokenBundle(query="EMPTY", mint="11111111111111111111111111111111")
        empty_res = analyze_bundle(empty_bundle, empty_log)
        self.assertIsNone(empty_res.composite_score)
        self.assertEqual(empty_res.verdict_band, "Insufficient data")
        self.assertEqual(empty_res.scored_pillars, 0)

    def test_composite_coverage_qualifier_2_pillar_vs_5_pillar(self) -> None:
        # F5: 5-pillar bundle -> risk band + "5/5 pillars" across MD, HTML, Compare, CLI
        b5, l5 = load_bundle_from_fixture(FIXTURES_DIR / "bonk_bundle.json")
        r5 = analyze_bundle(b5, l5)
        self.assertEqual(r5.scored_pillars, 5)
        self.assertEqual(r5.total_pillars, 5)
        expected_verdict_5 = f"{r5.verdict_band} ({r5.composite_score:.1f}/100, based on 5/5 pillars)"

        md5 = render_markdown(r5)
        html5 = render_html(r5)
        self.assertIn(expected_verdict_5, md5)
        self.assertIn("5/5 pillars", html5)
        self.assertIn(f"{r5.composite_score:.1f}/100 (based on 5/5 pillars)", html5)

        buf5 = io.StringIO()
        with redirect_stdout(buf5):
            _print_summary(r5, [])
        self.assertIn(expected_verdict_5, buf5.getvalue())

        # F5: 2-pillar bundle -> verdict becomes "Insufficient data" (no risk band), still shows sub-scores
        log = SourceLog()
        e = log.record("CoinGecko", "/token", 200, "2026-12-06T08:00:00Z")
        b2 = TokenBundle(
            query="TWO",
            mint="11111111111111111111111111111111",
            token_payload={
                "data": {
                    "attributes": {
                        "name": "Two Pillar",
                        "symbol": "TWO",
                        "price_usd": "1.0",
                        "total_reserve_in_usd": "500000.0",
                    }
                }
            },
            token_ref=e.key,
            coin_payload={"id": "two", "market_cap_rank": 120},
            coin_ref=e.key,
            rpc_info=RpcMintInfo(available=False, mint="11111111111111111111111111111111", error="offline"),
        )
        r2 = analyze_bundle(b2, log)
        self.assertEqual(r2.scored_pillars, 2)
        self.assertIsNotNone(r2.composite_score)
        self.assertEqual(r2.verdict_band, "Insufficient data")

        md2 = render_markdown(r2)
        html2 = render_html(r2)
        self.assertIn("## Verdict: Insufficient data (based on 2/5 pillars)", md2)
        self.assertNotIn("Lower risk", md2)
        self.assertNotIn("Moderate", md2)
        self.assertIn("Liquidity:", md2)
        self.assertIn("Maturity &amp; Presence", html2)
        self.assertIn("Insufficient data (based on 2/5 pillars)", html2)

        cmp_md = render_compare_markdown(r5, r2)
        cmp_html = render_compare_html(r5, r2)
        self.assertIn(expected_verdict_5, cmp_md)
        self.assertIn("Insufficient data (based on 2/5 pillars)", cmp_md)
        self.assertIn("Insufficient data (based on 2/5 pillars)", cmp_html)

        buf2 = io.StringIO()
        with redirect_stdout(buf2):
            _print_summary(r2, [])
        self.assertIn("Verdict: Insufficient data (based on 2/5 pillars)", buf2.getvalue())

    def test_rpc_disagreement_and_unavailable_states(self) -> None:
        bundle, log = load_bundle_from_fixture(FIXTURES_DIR / "bonk_bundle.json")
        agree_res = analyze_bundle(bundle, log)
        agree_sec = next(s for s in agree_res.subscores if s.key == "security_flags").score

        disagree_bundle = copy.deepcopy(bundle)
        disagree_bundle.rpc_info.mint_authority = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
        disagree_res = analyze_bundle(disagree_bundle, log)
        self.assertEqual(disagree_res.cross_check.mint_status, "DISAGREE")
        self.assertEqual(disagree_res.cross_check.freeze_status, "AGREE")
        disagree_sec = next(s for s in disagree_res.subscores if s.key == "security_flags").score
        self.assertIsNotNone(agree_sec)
        self.assertIsNotNone(disagree_sec)
        self.assertLess(disagree_sec, agree_sec)

        unavail_bundle = copy.deepcopy(bundle)
        unavail_bundle.rpc_info = RpcMintInfo(available=False, mint=bundle.mint, error="timeout")
        unavail_res = analyze_bundle(unavail_bundle, log)
        self.assertEqual(unavail_res.cross_check.mint_status, "RPC unavailable")
        self.assertEqual(unavail_res.cross_check.freeze_status, "RPC unavailable")

    def test_html_escapes_script_injection_and_blocks_javascript_urls(self) -> None:
        bundle, log = load_bundle_from_fixture(FIXTURES_DIR / "bonk_bundle.json")
        bundle = copy.deepcopy(bundle)
        xss = "<script>alert('xss')</script>"
        bundle.token_payload["data"]["attributes"]["name"] = f"Evil {xss}"
        bundle.token_payload["data"]["attributes"]["symbol"] = f"EVIL{xss}"
        bundle.token_payload["data"]["attributes"]["image_url"] = "javascript:alert(1)"
        bundle.pools_payload["data"][0]["attributes"]["name"] = f"Pool {xss}"
        bundle.top_holders_payload["data"]["attributes"]["holders"][0]["label"] = f"Holder {xss}"

        res = analyze_bundle(bundle, log)
        doc = render_html(res)

        self.assertNotIn("<script>", doc)
        self.assertIn("&lt;script&gt;", doc)
        self.assertNotIn("javascript:alert", doc)
        self.assertIn("Data provided by CoinGecko", doc)
        self.assertIn("On-chain data provided by GeckoTerminal", doc)
        self.assertIn("Powered by CoinGecko API", doc)
        self.assertIn("<svg", doc)

    def test_compare_renderers_produce_unified_sources(self) -> None:
        b1, l1 = load_bundle_from_fixture(FIXTURES_DIR / "bonk_bundle.json")
        b2, l2 = load_bundle_from_fixture(FIXTURES_DIR / "sol_bundle.json")
        r1 = analyze_bundle(b1, l1)
        r2 = analyze_bundle(b2, l2)

        cmp_md = render_compare_markdown(r1, r2)
        self.assertIn("BONK vs SOL", cmp_md)
        self.assertIn("Source appendix", cmp_md)
        self.assertIn("Data provided by CoinGecko", cmp_md)
        self.assertIn("On-chain data provided by GeckoTerminal", cmp_md)

        cmp_html = render_compare_html(r1, r2)
        self.assertIn("BONK vs SOL", cmp_html)
        self.assertIn("Powered by CoinGecko API", cmp_html)

    def test_category_selector_priority_ladder_and_exclusions(self) -> None:
        # F1: category_list has id/name variations and ecosystem/chain/index traps
        cat_list = [
            {"category_id": "bnb-chain-ecosystem", "name": "BNB Chain Ecosystem"},
            {"category_id": "gmci-30-index", "name": "GMCI 30 Index"},
            {"category_id": "coinbase-50-index", "name": "Coinbase 50 Index"},
            {"category_id": "made-in-usa", "name": "Made in USA"},
            {"category_id": "layer-1", "name": "Layer 1 (L1)"},
            {"category_id": "bridged-tokens", "name": "Bridged-Tokens"},
            {"category_id": "wrapped-tokens", "name": "Wrapped-Tokens"},
            {"category_id": "solana-ecosystem", "name": "Solana Ecosystem"},
            {"category_id": "dog-themed-coins", "name": "Dog-Themed"},
            {"category_id": "meme-token", "name": "Meme"},
            {"category_id": "solana-meme-coins", "name": "Solana Meme"},
            {"category_id": "decentralized-exchange", "name": "Decentralized Exchange (DEX)"},
            {"category_id": "decentralized-finance-defi", "name": "DeFi"},
        ]

        # BONK-like list with BNB Chain Ecosystem first -> must pick Solana Meme (or Meme), never BNB Chain Ecosystem
        bonk_cats = ["BNB Chain Ecosystem", "GMCI 30 Index", "Dog-Themed", "Meme", "Solana Meme", "Solana Ecosystem"]
        self.assertEqual(_select_category_id(bonk_cats, cat_list), ("solana-meme-coins", "Solana Meme"))

        # BONK-like without Solana Meme -> picks Meme over Dog-Themed / BNB Chain Ecosystem
        bonk_cats_no_sol_meme = ["BNB Chain Ecosystem", "Made in USA", "Dog-Themed", "Meme", "Solana Ecosystem"]
        self.assertEqual(_select_category_id(bonk_cats_no_sol_meme, cat_list), ("meme-token", "Meme"))

        # Hyphen/space and category_id matching
        self.assertEqual(_select_category_id(["solana meme coins"], cat_list), ("solana-meme-coins", "Solana Meme"))

        # JUP-like list -> selects DEX/functional category, never ecosystem/index/made-in-usa
        jup_cats = ["Solana Ecosystem", "Coinbase 50 Index", "Made in USA", "DeFi", "Decentralized Exchange (DEX)"]
        self.assertEqual(
            _select_category_id(jup_cats, cat_list),
            ("decentralized-exchange", "Decentralized Exchange (DEX)"),
        )

        # List with only ecosystems -> Solana Ecosystem
        eco_only = ["BNB Chain Ecosystem", "Layer 1 (L1)", "Solana Ecosystem"]
        self.assertEqual(_select_category_id(eco_only, cat_list), ("solana-ecosystem", "Solana Ecosystem"))

        # Non-Solana ecosystems / exclusions only or empty -> None
        self.assertEqual(_select_category_id(["BNB Chain Ecosystem", "Wrapped-Tokens"], cat_list), (None, None))
        self.assertEqual(_select_category_id([], cat_list), (None, None))

    def test_category_rung_fallback_self_exclusion_and_memo_line(self) -> None:
        # F1: If top rung returns only self, try next ladder rung; exclude self; cap at 6; print Category chosen line
        mint = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"

        class StubCategoryClient:
            def get(self, path, params=None, source_log=None, raise_on_auth=False):
                log = source_log if source_log is not None else SourceLog()
                if path == "/search":
                    data = {"coins": [{"id": "bonk", "symbol": "BONK", "name": "Bonk", "market_cap_rank": 163}]}
                    status = 200
                elif path == "/coins/bonk":
                    data = {
                        "id": "bonk",
                        "symbol": "bonk",
                        "name": "Bonk",
                        "categories": ["Solana Meme", "Meme", "Solana Ecosystem"],
                        "platforms": {"solana": mint},
                    }
                    status = 200
                elif path == f"/onchain/networks/solana/tokens/{mint}":
                    data = {"data": {"attributes": {"address": mint, "name": "Bonk", "symbol": "BONK", "price_usd": "0.00001"}}}
                    status = 200
                elif path == "/coins/categories/list":
                    data = [
                        {"category_id": "solana-meme-coins", "name": "Solana Meme"},
                        {"category_id": "meme-token", "name": "Meme"},
                        {"category_id": "solana-ecosystem", "name": "Solana Ecosystem"},
                    ]
                    status = 200
                elif path == "/coins/markets":
                    cat = (params or {}).get("category")
                    if cat == "solana-meme-coins":
                        # Only self -> should fall back to next rung ("meme-token")
                        data = [{"id": "bonk", "symbol": "bonk", "name": "Bonk", "current_price": 0.00001}]
                    else:
                        # 8 peers including self -> exclude self, cap at 6
                        data = [{"id": "bonk", "symbol": "bonk", "name": "Bonk", "current_price": 0.00001}] + [
                            {
                                "id": f"peer-{i}",
                                "symbol": f"p{i}",
                                "name": f"Peer {i}",
                                "current_price": float(i),
                                "market_cap": 1000 * i,
                                "price_change_percentage_24h": 1.0,
                                "market_cap_rank": 50 + i,
                            }
                            for i in range(1, 9)
                        ]
                    status = 200
                else:
                    data = None
                    status = 404
                entry = log.record("CoinGecko", path, status, "2026-12-06T08:40:00Z")
                return ApiResult(ok=(status == 200), status=status, data=data, source_entry=entry)

        class StubRpc:
            def inspect_mint(self, m, source_log=None):
                return RpcMintInfo(available=False, mint=m, error="offline", source_refs=[])

        bundle, log = fetch_token_bundle("BONK", StubCategoryClient(), StubRpc())  # type: ignore[arg-type]
        res = analyze_bundle(bundle, log)
        self.assertEqual(res.category_id, "meme-token")
        self.assertEqual(res.category_rung, 1)
        self.assertEqual(len(res.comparables), 6)
        self.assertNotIn("bonk", [p.coin_id for p in res.comparables])

        md = render_markdown(res)
        self.assertIn("Category chosen: Meme (priority rung 1)", md)
        html_doc = render_html(res)
        self.assertIn("Category chosen: <strong>Meme</strong> (priority rung 1)", html_doc)

    def test_rpc_non_mint_account_rejected(self) -> None:
        # F3: token-account shaped payload (parsed type="account") must return available=False, never Revoked
        token_acct_payload = {
            "available": True,
            "source_refs": ["S1"],
            "slot": 123456,
            "account_info": {
                "value": {
                    "owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
                    "data": {
                        "parsed": {
                            "type": "account",
                            "info": {
                                "mint": "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263",
                                "owner": "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin",
                                "tokenAmount": {"amount": "100"},
                            },
                        }
                    },
                }
            },
        }
        info_bundle = parse_rpc_bundle_dict("TestMint111111111111111111111111111111111", token_acct_payload)
        self.assertFalse(info_bundle.available)
        self.assertIn("account is not an SPL mint (parsed type=account)", info_bundle.error or "")

        # Also test SolanaRpcClient.inspect_mint directly
        rpc = SolanaRpcClient()

        def fake_call(method, params, source_log=None):
            log = source_log if source_log is not None else SourceLog()
            entry = log.record("Solana RPC", f"RPC POST {method}", 200, "2026-12-06T08:40:00Z")
            if method == "getAccountInfo":
                return True, token_acct_payload["account_info"], entry, None
            if method == "getSlot":
                return True, 123456, entry, None
            return True, {}, entry, None

        rpc._call = fake_call  # type: ignore[method-assign]
        rpc_info = rpc.inspect_mint("TestMint111111111111111111111111111111111", SourceLog())
        self.assertFalse(rpc_info.available)
        self.assertIn("account is not an SPL mint (parsed type=account)", rpc_info.error or "")

        # Downstream analyze_bundle must report RPC unavailable, never Revoked
        b = TokenBundle(query="TEST", mint="TestMint111111111111111111111111111111111", rpc_info=rpc_info)
        res = analyze_bundle(b, SourceLog())
        self.assertEqual(res.cross_check.rpc_mint_authority, "RPC unavailable")
        self.assertEqual(res.cross_check.rpc_freeze_authority, "RPC unavailable")
        self.assertNotIn("Revoked", res.cross_check.rpc_mint_authority)

    def test_maturity_narrative_missing_pools_never_says_zero_observed(self) -> None:
        # F4: missing pools must say "pool count unknown" and never "0 observed pools" or pool-age claims
        log = SourceLog()
        e = log.record("CoinGecko", "/coins/nopools", 200, "2026-12-06T08:00:00Z")
        bundle = TokenBundle(
            query="NOPOOLS",
            mint="11111111111111111111111111111111",
            coin_payload={"id": "nopools", "market_cap_rank": 150},
            coin_ref=e.key,
            pools_payload=None,
            token_payload={"data": {"attributes": {"name": "No Pools", "symbol": "NOP"}}, "included": []},
            token_ref=e.key,
        )
        res = analyze_bundle(bundle, log)
        mat = next(s for s in res.subscores if s.key == "maturity_presence")
        self.assertEqual(mat.status, "scored")
        self.assertIn("pool count unknown", mat.explanation)
        self.assertNotIn("0 observed pools", mat.explanation)
        self.assertNotIn("oldest pool", mat.explanation)

    def test_markdown_escaping_and_safe_links(self) -> None:
        # F6: hostile name/symbol/pool/holder/peer/url renders inert in .md
        bundle, log = load_bundle_from_fixture(FIXTURES_DIR / "bonk_bundle.json")
        bundle = copy.deepcopy(bundle)
        hostile = "<script>[x](javascript:alert(1))|y"
        bundle.token_payload["data"]["attributes"]["name"] = hostile
        bundle.token_payload["data"]["attributes"]["symbol"] = hostile
        bundle.pools_payload["data"][0]["attributes"]["name"] = f"Pool {hostile}"
        bundle.top_holders_payload["data"]["attributes"]["holders"][0]["label"] = f"Lbl {hostile}"
        bundle.comparables_payload[0]["name"] = f"Peer {hostile}"
        bundle.comparables_payload[0]["symbol"] = hostile

        res = analyze_bundle(bundle, log)
        res.solscan_token_url = "javascript:alert(1)"
        res.pools[0].solscan_url = "javascript:alert(2)"
        res.top_holders[0].solscan_url = "data:text/html,<script>"

        md = render_markdown(res)
        self.assertNotIn("<script>", md)
        self.assertNotIn("[x](javascript:", md)
        self.assertNotIn("[Solscan](javascript:", md)
        self.assertNotIn("](data:", md)
        self.assertIn(r"\<script\>\[x\](javascript:alert(1))\|y", md)

        cmp_md = render_compare_markdown(res, res)
        self.assertNotIn("<script>", cmp_md)
        self.assertNotIn("[x](javascript:", cmp_md)
        self.assertIn(r"\<script\>\[x\](javascript:alert(1))\|y", cmp_md)

    def test_authority_identity_comparison_branches(self) -> None:
        # F7: test all _compare_authority branches and analyze_bundle integration
        pk_a = "9xQeWvG816bUx9EPjHmaT23yvVM2ZWbrrpZb9PusVFin"
        pk_b = "58oQChx4yWmvKdwLLZzBi4ChoCc2fqCUWBkwMihLYQo2"

        self.assertEqual(_compare_authority(False, False, None), "RPC unavailable")
        self.assertEqual(_compare_authority(None, True, False), "CoinGecko unavailable")
        self.assertEqual(_compare_authority(False, True, False), "AGREE")
        self.assertEqual(_compare_authority(True, True, False), "DISAGREE")
        self.assertEqual(_compare_authority(False, True, True, rpc_pubkey=pk_a), "DISAGREE")
        self.assertEqual(
            _compare_authority(True, True, True, cg_pubkey=None, rpc_pubkey=pk_a),
            "AGREE (state only; CoinGecko does not publish the authority pubkey)",
        )
        self.assertEqual(
            _compare_authority(True, True, True, cg_pubkey=pk_a, rpc_pubkey=pk_a),
            "AGREE",
        )
        self.assertEqual(
            _compare_authority(True, True, True, cg_pubkey=pk_a, rpc_pubkey=pk_b),
            "DISAGREE",
        )

        # Integration via analyze_bundle: active yes/no flag -> state-only AGREE; differing pubkey -> DISAGREE + penalty
        bundle, log = load_bundle_from_fixture(FIXTURES_DIR / "bonk_bundle.json")
        state_only = copy.deepcopy(bundle)
        state_only.info_payload["data"]["attributes"]["mint_authority"] = "yes"
        state_only.rpc_info.mint_authority = pk_a
        r_state = analyze_bundle(state_only, log)
        self.assertEqual(
            r_state.cross_check.mint_status,
            "AGREE (state only; CoinGecko does not publish the authority pubkey)",
        )

        pubkey_mismatch = copy.deepcopy(bundle)
        pubkey_mismatch.info_payload["data"]["attributes"]["mint_authority"] = pk_a
        pubkey_mismatch.rpc_info.mint_authority = pk_b
        r_mismatch = analyze_bundle(pubkey_mismatch, log)
        self.assertEqual(r_mismatch.cross_check.mint_status, "DISAGREE")

        pubkey_match = copy.deepcopy(bundle)
        pubkey_match.info_payload["data"]["attributes"]["mint_authority"] = pk_a
        pubkey_match.rpc_info.mint_authority = pk_a
        r_match = analyze_bundle(pubkey_match, log)
        self.assertEqual(r_match.cross_check.mint_status, "AGREE")
        sec_match = next(s for s in r_match.subscores if s.key == "security_flags").score
        sec_mismatch = next(s for s in r_mismatch.subscores if s.key == "security_flags").score
        self.assertIsNotNone(sec_match)
        self.assertIsNotNone(sec_mismatch)
        self.assertLess(sec_mismatch, sec_match)

    def test_defensive_parsing_with_malformed_nested_types(self) -> None:
        # F9: string/list junk in nested fields should never crash analyze_bundle or renderers
        log = SourceLog()
        e = log.record("CoinGecko", "/token", 200, "2026-12-06T08:00:00Z")
        junk_bundle = TokenBundle(
            query="JUNK",
            mint="11111111111111111111111111111111",
            token_payload={
                "data": {
                    "attributes": {
                        "name": "Junk Token",
                        "symbol": "JUNK",
                        "volume_usd": "not-a-dict",
                        "price_change_percentage": ["bad", "list"],
                    }
                },
                "included": [
                    {
                        "type": "pool",
                        "id": "solana_Pool1",
                        "attributes": {
                            "name": "Pool1",
                            "volume_usd": "bad-vol",
                            "transactions": "bad-tx",
                        },
                        "relationships": "bad-rel",
                    }
                ],
            },
            token_ref=e.key,
            info_payload={
                "data": {
                    "attributes": {
                        "holders": "not-a-dict",
                        "websites": "https://not-a-list.example",
                    }
                }
            },
            info_ref=e.key,
            coin_payload={"id": "junk", "market_data": ["bad"], "categories": "not-a-list", "image": "bad"},
            coin_ref=e.key,
            simple_price_payload={
                "data": {
                    "attributes": {
                        "token_prices": "not-a-dict",
                        "h24_price_change_percentage": ["bad"],
                    }
                }
            },
            simple_price_ref=e.key,
            ohlcv_payload={"data": {"attributes": {"ohlcv_list": "not-a-list"}}},
            holders_chart_payload={"data": {"attributes": {"token_holders_list": "not-a-list"}}},
            top_holders_payload={"data": {"attributes": {"holders": "not-a-list"}}},
            pools_payload={"data": "not-a-list"},
        )
        res = analyze_bundle(junk_bundle, log)
        self.assertEqual(res.price_usd.display, NOT_AVAILABLE)
        self.assertEqual(res.volume_24h_usd.display, NOT_AVAILABLE)
        self.assertEqual(res.socials["websites"], [])
        md = render_markdown(res)
        html_doc = render_html(res)
        self.assertIn(NOT_AVAILABLE, md)
        self.assertIn("Junk Token", html_doc)

    def test_fetch_token_bundle_401_core_aborts_and_optional_warns(self) -> None:
        # F8: 401 on core token overview must raise ApiAuthError; optional failures record Warning in notes
        mint = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"

        class StubAuthCoreClient:
            def get(self, path, params=None, source_log=None, raise_on_auth=False):
                log = source_log if source_log is not None else SourceLog()
                if path == "/search":
                    entry = log.record("CoinGecko", path, 200, "2026-12-06T08:40:00Z")
                    return ApiResult(ok=True, status=200, data={"coins": [{"id": "bonk", "symbol": "BONK", "market_cap_rank": 163}]}, source_entry=entry)
                if path == "/coins/bonk":
                    entry = log.record("CoinGecko", path, 200, "2026-12-06T08:40:00Z")
                    return ApiResult(ok=True, status=200, data={"id": "bonk", "symbol": "bonk", "name": "Bonk", "platforms": {"solana": mint}}, source_entry=entry)
                if path == f"/onchain/networks/solana/tokens/{mint}":
                    entry = log.record("CoinGecko", path, 401, "2026-12-06T08:40:00Z")
                    if raise_on_auth:
                        raise ApiAuthError("CoinGecko rejected the API key (401) on core token call.")
                    return ApiResult(ok=False, status=401, data=None, source_entry=entry, error="HTTP 401")
                entry = log.record("CoinGecko", path, 404, "2026-12-06T08:40:00Z")
                return ApiResult(ok=False, status=404, data=None, source_entry=entry, error="HTTP 404")

        class StubRpc:
            def inspect_mint(self, m, source_log=None):
                return RpcMintInfo(available=False, mint=m, error="offline", source_refs=[])

        with self.assertRaises(ApiAuthError) as ctx:
            fetch_token_bundle("BONK", StubAuthCoreClient(), StubRpc())  # type: ignore[arg-type]
        self.assertIn("401", str(ctx.exception))

        # Optional call 403/500 after core succeeds -> degrades with Warning in SourceLog notes
        class StubOptionalFailClient:
            def get(self, path, params=None, source_log=None, raise_on_auth=False):
                log = source_log if source_log is not None else SourceLog()
                if path == f"/onchain/networks/solana/tokens/{mint}":
                    entry = log.record("CoinGecko", path, 200, "2026-12-06T08:40:00Z")
                    return ApiResult(
                        ok=True,
                        status=200,
                        data={"data": {"attributes": {"address": mint, "name": "Bonk", "symbol": "BONK", "price_usd": "0.00001"}}},
                        source_entry=entry,
                    )
                entry = log.record("CoinGecko", path, 403, "2026-12-06T08:40:00Z", note="HTTP 403: Forbidden")
                return ApiResult(ok=False, status=403, data=None, source_entry=entry, error="HTTP 403: Forbidden")

        bundle, log = fetch_token_bundle(mint, StubOptionalFailClient(), StubRpc())  # type: ignore[arg-type]
        self.assertIsNotNone(bundle.token_payload)
        notes = [e.note for e in log.entries if e.source == "CoinGecko" and e.status == 403]
        self.assertTrue(notes)
        self.assertTrue(all(n.startswith("Warning:") for n in notes))


if __name__ == "__main__":
    unittest.main()
