"""Offline unit tests for Solana address validation, ticker resolution, client cache/retry, and web UI."""

from __future__ import annotations

import io
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any
from unittest.mock import patch

from diligence.cli import _load_dotenv, _print_summary
from diligence.client import (
    ApiAuthError,
    ApiResult,
    CoinGeckoClient,
    ConfigurationError,
    MissingApiKeyError,
    SourceLog,
)
from diligence.report import render_html, render_markdown
from diligence.analyze import analyze_bundle, fetch_token_bundle
from diligence.resolve import TokenResolutionError, is_solana_address, resolve_token
from diligence.solana_rpc import RpcMintInfo
from diligence.web import create_server


class StubCoinGeckoClient:
    """In-memory stub simulating CoinGeckoClient.get() responses."""

    def __init__(self, routes: dict[tuple[str, str], tuple[int, Any]]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def get(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        source_log: SourceLog | None = None,
        raise_on_auth: bool = False,
    ) -> ApiResult:
        self.calls.append((path, params))
        log = source_log if source_log is not None else SourceLog()
        q = str((params or {}).get("query") or "")
        status, data = self.routes.get((path, q), self.routes.get((path, "*"), (404, None)))
        entry = log.record("CoinGecko", path, status, "2026-12-06T08:40:00Z")
        if status in (401, 403) and raise_on_auth:
            raise ApiAuthError(f"Auth failed ({status})")
        return ApiResult(
            ok=(status == 200),
            status=status,
            data=data,
            source_entry=entry,
            error=None if status == 200 else f"HTTP {status}",
        )


class TestResolveAndClient(unittest.TestCase):
    def test_solana_address_validation(self) -> None:
        self.assertTrue(is_solana_address("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"))
        self.assertTrue(is_solana_address("So11111111111111111111111111111111111111112"))
        self.assertTrue(is_solana_address("1" * 32))
        self.assertTrue(is_solana_address("9" * 44))

        self.assertFalse(is_solana_address(""))
        self.assertFalse(is_solana_address("BONK"))
        self.assertFalse(is_solana_address("1" * 31))
        self.assertFalse(is_solana_address("1" * 45))
        # Base58 excludes 0, O, I, l
        self.assertFalse(is_solana_address("0" + "1" * 43))
        self.assertFalse(is_solana_address("O" + "1" * 43))
        self.assertFalse(is_solana_address("I" + "1" * 43))
        self.assertFalse(is_solana_address("l" + "1" * 43))
        self.assertFalse(is_solana_address("DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB26!"))
        # F12: true 32-byte decoded length validation (reject 23-byte, 31-byte, 33-byte encodings)
        self.assertFalse(is_solana_address("2" * 32))
        self.assertFalse(is_solana_address("4uQeVj5tqViQh7yWWGStvkEG1Zmhx6uasJtWCJziofL"))  # 31 bytes (43 chars)
        self.assertFalse(is_solana_address("JEKNVnkbo3jma5nREBBJCDoXFVeKkD56V3xKrvRmWxFH"))  # 33 bytes (44 chars)
        self.assertTrue(is_solana_address("JEKNVnkbo3jma5nREBBJCDoXFVeKkD56V3xKrvRmWxFG"))   # 32 bytes (44 chars)

    def test_resolve_direct_address(self) -> None:
        mint = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
        stub = StubCoinGeckoClient(
            {
                (f"/onchain/networks/solana/tokens/{mint}", "*"): (
                    200,
                    {
                        "data": {
                            "attributes": {
                                "address": mint,
                                "name": "Bonk",
                                "symbol": "BONK",
                                "coingecko_coin_id": "bonk",
                            }
                        }
                    },
                )
            }
        )
        log = SourceLog()
        resolved = resolve_token(mint, stub, source_log=log)  # type: ignore[arg-type]
        self.assertEqual(resolved.mint, mint)
        self.assertEqual(resolved.coin_id, "bonk")
        self.assertEqual(resolved.resolution_method, "direct_address")
        self.assertEqual(len(log.entries), 1)

    def test_resolve_ticker_via_search_and_platforms(self) -> None:
        mint = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
        stub = StubCoinGeckoClient(
            {
                ("/search", "bonk"): (
                    200,
                    {
                        "coins": [
                            {"id": "bonk-copy", "symbol": "BONKC", "market_cap_rank": 900},
                            {"id": "bonk", "symbol": "BONK", "market_cap_rank": 163},
                        ]
                    },
                ),
                ("/coins/bonk", "*"): (
                    200,
                    {
                        "id": "bonk",
                        "name": "Bonk",
                        "symbol": "bonk",
                        "platforms": {"solana": mint},
                    },
                ),
            }
        )
        resolved = resolve_token("bonk", stub)  # type: ignore[arg-type]
        self.assertEqual(resolved.mint, mint)
        self.assertEqual(resolved.coin_id, "bonk")
        self.assertEqual(resolved.resolution_method, "coingecko_search_platform")

    def test_resolve_ticker_fallback_to_onchain_pool_search(self) -> None:
        longtail_mint = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
        stub = StubCoinGeckoClient(
            {
                ("/search", "JUP"): (200, {"coins": []}),
                ("/onchain/search/pools", "JUP"): (
                    200,
                    {
                        "data": [
                            {
                                "attributes": {"name": "JUP / SOL"},
                                "relationships": {
                                    "base_token": {"data": {"id": f"solana_{longtail_mint}"}},
                                    "quote_token": {
                                        "data": {
                                            "id": "solana_So11111111111111111111111111111111111111112"
                                        }
                                    },
                                },
                            }
                        ]
                    },
                ),
            }
        )
        resolved = resolve_token("JUP", stub)  # type: ignore[arg-type]
        self.assertEqual(resolved.mint, longtail_mint)
        self.assertEqual(resolved.resolution_method, "onchain_pool_search")

    def test_pool_search_rejects_unmatched_and_matches_second_pool(self) -> None:
        # F2: pool search with no symbol/name match must raise TokenResolutionError
        wrong_mint = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
        target_mint = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
        stub_no_match = StubCoinGeckoClient(
            {
                ("/search", "ZZZNOTAREALTOKEN"): (200, {"coins": []}),
                ("/onchain/search/pools", "ZZZNOTAREALTOKEN"): (
                    200,
                    {
                        "data": [
                            {
                                "attributes": {"name": "BONK / SOL"},
                                "relationships": {
                                    "base_token": {"data": {"id": f"solana_{wrong_mint}"}},
                                    "quote_token": {"data": {"id": "solana_So11111111111111111111111111111111111111112"}},
                                },
                            }
                        ],
                        "included": [
                            {
                                "id": f"solana_{wrong_mint}",
                                "type": "token",
                                "attributes": {"address": wrong_mint, "symbol": "BONK", "name": "Bonk"},
                            }
                        ],
                    },
                ),
            }
        )
        with self.assertRaises(TokenResolutionError):
            resolve_token("ZZZNOTAREALTOKEN", stub_no_match)  # type: ignore[arg-type]

        # Whole-word check must not match substring (e.g. "CAT" vs "Catalyst")
        stub_partial_word = StubCoinGeckoClient(
            {
                ("/search", "CAT"): (200, {"coins": []}),
                ("/onchain/search/pools", "CAT"): (
                    200,
                    {
                        "data": [
                            {
                                "attributes": {"name": "CATALYST / SOL"},
                                "relationships": {
                                    "base_token": {"data": {"id": f"solana_{wrong_mint}"}},
                                },
                            }
                        ],
                        "included": [
                            {
                                "id": f"solana_{wrong_mint}",
                                "type": "token",
                                "attributes": {"address": wrong_mint, "symbol": "CATALYST", "name": "Catalyst"},
                            }
                        ],
                    },
                ),
            }
        )
        with self.assertRaises(TokenResolutionError):
            resolve_token("CAT", stub_partial_word)  # type: ignore[arg-type]

        # F2: exact symbol match on second pool resolves to that mint
        stub_second_pool = StubCoinGeckoClient(
            {
                ("/search", "JUP"): (200, {"coins": []}),
                ("/onchain/search/pools", "JUP"): (
                    200,
                    {
                        "data": [
                            {
                                "attributes": {"name": "OTHER / SOL"},
                                "relationships": {"base_token": {"data": {"id": f"solana_{wrong_mint}"}}},
                            },
                            {
                                "attributes": {"name": "JUP / SOL"},
                                "relationships": {"base_token": {"data": {"id": f"solana_{target_mint}"}}},
                            },
                        ],
                        "included": [
                            {
                                "id": f"solana_{wrong_mint}",
                                "type": "token",
                                "attributes": {"address": wrong_mint, "symbol": "OTHER", "name": "Other Token"},
                            },
                            {
                                "id": f"solana_{target_mint}",
                                "type": "token",
                                "attributes": {"address": target_mint, "symbol": "JUP", "name": "Jupiter"},
                            },
                        ],
                    },
                ),
            }
        )
        resolved = resolve_token("JUP", stub_second_pool)  # type: ignore[arg-type]
        self.assertEqual(resolved.mint, target_mint)
        self.assertEqual(resolved.symbol, "JUP")

    def test_duplicate_ticker_ambiguity_warning_presence_and_absence(self) -> None:
        # F11: 2 Solana tokens sharing exact symbol -> warning present & carried into memo header
        mint_real = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"
        mint_copy = "JUPyiwrYJFskUPiHa7hkeR8VUtAeFoSYbKedZNsDvCN"
        stub_dup = StubCoinGeckoClient(
            {
                ("/search", "BONK"): (
                    200,
                    {
                        "coins": [
                            {"id": "bonk", "symbol": "BONK", "name": "Bonk", "market_cap_rank": 163},
                            {"id": "bonk-sol-clone", "symbol": "BONK", "name": "Bonk Clone", "market_cap_rank": 900},
                        ]
                    },
                ),
                ("/coins/bonk", "*"): (
                    200,
                    {"id": "bonk", "name": "Bonk", "symbol": "bonk", "platforms": {"solana": mint_real}},
                ),
                ("/coins/bonk-sol-clone", "*"): (
                    200,
                    {"id": "bonk-sol-clone", "name": "Bonk Clone", "symbol": "bonk", "platforms": {"solana": mint_copy}},
                ),
                (f"/onchain/networks/solana/tokens/{mint_real}", "*"): (
                    200,
                    {"data": {"attributes": {"address": mint_real, "name": "Bonk", "symbol": "BONK", "price_usd": "0.00001"}}},
                ),
            }
        )

        class StubRpc:
            def inspect_mint(self, m, source_log=None):
                return RpcMintInfo(available=False, mint=m, error="offline", source_refs=[])

        bundle, log = fetch_token_bundle("BONK", stub_dup, StubRpc())  # type: ignore[arg-type]
        self.assertEqual(bundle.mint, mint_real)
        self.assertEqual(len(bundle.warnings), 1)
        self.assertIn(
            f"Ambiguous ticker: 2 Solana tokens share symbol BONK; using highest market-cap match Bonk ({mint_real}). Pass the mint address to disambiguate.",
            bundle.warnings[0],
        )

        res = analyze_bundle(bundle, log)
        md = render_markdown(res)
        html_doc = render_html(res)
        self.assertIn("Ambiguous ticker: 2 Solana tokens share symbol BONK", md)
        self.assertIn("Ambiguous ticker: 2 Solana tokens share symbol BONK", html_doc)
        cli_buf = io.StringIO()
        with redirect_stdout(cli_buf):
            _print_summary(res, [])
        self.assertIn("Warning: Ambiguous ticker: 2 Solana tokens share symbol BONK", cli_buf.getvalue())

        # Absence: second coin shares symbol BONK but is on Ethereum only (not Solana) -> no warning
        stub_single_sol = StubCoinGeckoClient(
            {
                ("/search", "BONK"): (
                    200,
                    {
                        "coins": [
                            {"id": "bonk", "symbol": "BONK", "name": "Bonk", "market_cap_rank": 163},
                            {"id": "bonk-eth", "symbol": "BONK", "name": "Bonk ETH", "market_cap_rank": 900},
                        ]
                    },
                ),
                ("/coins/bonk", "*"): (
                    200,
                    {"id": "bonk", "name": "Bonk", "symbol": "bonk", "platforms": {"solana": mint_real}},
                ),
                ("/coins/bonk-eth", "*"): (
                    200,
                    {"id": "bonk-eth", "name": "Bonk ETH", "symbol": "bonk", "platforms": {"ethereum": "0x1234"}},
                ),
            }
        )
        res_clean = resolve_token("BONK", stub_single_sol)  # type: ignore[arg-type]
        self.assertEqual(res_clean.mint, mint_real)
        self.assertEqual(res_clean.warnings, [])

    def test_resolve_unknown_and_auth_error(self) -> None:
        stub_unknown = StubCoinGeckoClient(
            {
                ("/search", "NOPE"): (200, {"coins": []}),
                ("/onchain/search/pools", "NOPE"): (200, {"data": []}),
            }
        )
        with self.assertRaises(TokenResolutionError):
            resolve_token("NOPE", stub_unknown)  # type: ignore[arg-type]

        stub_auth = StubCoinGeckoClient({("/search", "BONK"): (401, None)})
        with self.assertRaises(ApiAuthError):
            resolve_token("BONK", stub_auth)  # type: ignore[arg-type]

    def test_client_config_cache_and_429_retry(self) -> None:
        with self.assertRaises(MissingApiKeyError):
            CoinGeckoClient(api_key="")
        with self.assertRaises(ConfigurationError):
            CoinGeckoClient(api_key="test-placeholder", plan="enterprise")

        demo_client = CoinGeckoClient(api_key="test-placeholder", plan="demo")
        self.assertEqual(demo_client.base_url, "https://api.coingecko.com/api/v3")
        self.assertEqual(demo_client.auth_header, "x-cg-demo-api-key")

        with tempfile.TemporaryDirectory() as tmpdir:
            sleeps: list[float] = []
            calls = {"count": 0}
            client = CoinGeckoClient(
                api_key="test-placeholder",
                plan="pro",
                cache_dir=Path(tmpdir),
                cache_ttl=120,
                use_cache=True,
                sleeper=lambda secs: sleeps.append(secs),
            )

            def fake_http_once(url: str):
                calls["count"] += 1
                if calls["count"] == 1:
                    return 429, None, "HTTP 429: Too Many Requests"
                return 200, {"gecko_says": "(V3) To the Moon!"}, None

            client._http_get_once = fake_http_once  # type: ignore[method-assign]

            log = SourceLog()
            res1 = client.get("/ping", source_log=log)
            self.assertTrue(res1.ok)
            self.assertEqual(sleeps, [2.0])
            self.assertEqual(calls["count"], 2)
            self.assertEqual(res1.source_entry.note, "retried once after 429")

            # Second call within TTL hits disk cache
            res2 = client.get("/ping", source_log=log)
            self.assertTrue(res2.ok)
            self.assertTrue(res2.cached)
            self.assertEqual(calls["count"], 2)

    def test_client_500_retry_network_retry_and_retry_after_header(self) -> None:
        # F8: transport-level 500-then-200, URLError-then-200, and Retry-After header (capped at 10s)
        class FakeResp:
            def __init__(self, status: int, body: dict[str, Any]) -> None:
                self.status = status
                self._raw = json.dumps(body).encode("utf-8")

            def read(self) -> bytes:
                return self._raw

            def __enter__(self) -> "FakeResp":
                return self

            def __exit__(self, *args: Any) -> None:
                return None

        # 1) 500 then 200
        sleeps_500: list[float] = []
        seq_500 = [
            urllib.error.HTTPError("https://api", 500, "Internal Server Error", {}, io.BytesIO(b'{"error":"oops"}')),
            FakeResp(200, {"gecko_says": "ok"}),
        ]
        client_500 = CoinGeckoClient(
            api_key="test-placeholder",
            use_cache=False,
            sleeper=lambda s: sleeps_500.append(s),
        )
        with patch("urllib.request.urlopen", side_effect=seq_500):
            r500 = client_500.get("/ping")
        self.assertTrue(r500.ok)
        self.assertEqual(sleeps_500, [2.0])
        self.assertEqual(r500.source_entry.note, "retried once after 500")

        # 2) URLError then 200
        sleeps_net: list[float] = []
        seq_net = [
            urllib.error.URLError("timed out"),
            FakeResp(200, {"gecko_says": "recovered"}),
        ]
        client_net = CoinGeckoClient(
            api_key="test-placeholder",
            use_cache=False,
            sleeper=lambda s: sleeps_net.append(s),
        )
        with patch("urllib.request.urlopen", side_effect=seq_net):
            rnet = client_net.get("/ping")
        self.assertTrue(rnet.ok)
        self.assertEqual(sleeps_net, [2.0])
        self.assertEqual(rnet.source_entry.note, "retried once after network error")

        # 3) 429 with Retry-After > 10s -> capped at 10.0s; Retry-After: 4 -> 4.0s
        sleeps_429: list[float] = []
        seq_429 = [
            urllib.error.HTTPError("https://api", 429, "Too Many", {"Retry-After": "42"}, io.BytesIO(b"")),  # type: ignore[arg-type]
            FakeResp(200, {"gecko_says": "ok"}),
        ]
        client_429 = CoinGeckoClient(
            api_key="test-placeholder",
            use_cache=False,
            sleeper=lambda s: sleeps_429.append(s),
        )
        with patch("urllib.request.urlopen", side_effect=seq_429):
            r429 = client_429.get("/ping")
        self.assertTrue(r429.ok)
        self.assertEqual(sleeps_429, [10.0])

        sleeps_429_short: list[float] = []
        seq_429_short = [
            urllib.error.HTTPError("https://api", 429, "Too Many", {"Retry-After": "4"}, io.BytesIO(b"")),  # type: ignore[arg-type]
            FakeResp(200, {"gecko_says": "ok"}),
        ]
        client_429_short = CoinGeckoClient(
            api_key="test-placeholder",
            use_cache=False,
            sleeper=lambda s: sleeps_429_short.append(s),
        )
        with patch("urllib.request.urlopen", side_effect=seq_429_short):
            r429_short = client_429_short.get("/ping")
        self.assertTrue(r429_short.ok)
        self.assertEqual(sleeps_429_short, [4.0])

    def test_dotenv_loading_and_env_precedence(self) -> None:
        # F10: load .env from cwd if present, existing env vars win
        with tempfile.TemporaryDirectory() as tmpdir:
            env_file = Path(tmpdir) / ".env"
            env_file.write_text(
                '# comment\nCOINGECKO_API_KEY="from-dotenv"\nexport COINGECKO_PLAN=demo\n',
                encoding="utf-8",
            )
            with patch.dict(os.environ, {}, clear=True):
                _load_dotenv(env_file)
                self.assertEqual(os.environ.get("COINGECKO_API_KEY"), "from-dotenv")
                self.assertEqual(os.environ.get("COINGECKO_PLAN"), "demo")

            with patch.dict(os.environ, {"COINGECKO_API_KEY": "from-shell"}, clear=True):
                _load_dotenv(env_file)
                self.assertEqual(os.environ.get("COINGECKO_API_KEY"), "from-shell")
                self.assertEqual(os.environ.get("COINGECKO_PLAN"), "demo")

    def test_web_ui_health_and_fixture_routes(self) -> None:
        server = create_server(host="127.0.0.1", port=0)
        port = server.server_port
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                payload = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(payload["status"], "ok")

            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/memo?token=BONK&fixture=1", timeout=5
            ) as resp:
                self.assertEqual(resp.status, 200)
                body = resp.read().decode("utf-8")
                self.assertIn("Data provided by CoinGecko", body)
                self.assertIn("On-chain data provided by GeckoTerminal", body)
                self.assertIn("based on 5/5 pillars", body)

            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/compare?a=BONK&b=SOL&fixture=1", timeout=5
            ) as resp:
                self.assertEqual(resp.status, 200)
                cmp_body = resp.read().decode("utf-8")
                self.assertIn("based on 5/5 pillars", cmp_body)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
