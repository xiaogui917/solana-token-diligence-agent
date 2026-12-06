"""Standard-library HTTP server providing a local web UI for Solana token diligence."""

from __future__ import annotations

import html
import json
import os
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from diligence.analyze import (
    AnalysisResult,
    analyze_bundle,
    fetch_token_bundle,
    load_bundle_from_fixture,
)
from diligence.client import (
    ApiAuthError,
    CoinGeckoClient,
    ConfigurationError,
    MissingApiKeyError,
)
from diligence.resolve import TokenResolutionError
from diligence.report import (
    _BASE_CSS,
    _attribution_top_html,
    _footer_html,
    render_compare_html,
    render_html,
)
from diligence.solana_rpc import SolanaRpcClient


def _fixtures_dir() -> Path:
    pkg_fixtures = Path(__file__).resolve().parent.parent / "fixtures"
    if pkg_fixtures.is_dir():
        return pkg_fixtures
    return Path.cwd() / "fixtures"


def _resolve_fixture_path(token_query: str) -> Path | None:
    q = token_query.strip().lower()
    fixtures = _fixtures_dir()
    mapping = {
        "bonk": fixtures / "bonk_bundle.json",
        "dezxaz8z7pnrnrjjz3wxborgixca6xjnb7yab1ppb263": fixtures / "bonk_bundle.json",
        "sol": fixtures / "sol_bundle.json",
        "so11111111111111111111111111111111111111112": fixtures / "sol_bundle.json",
        "wrapped-solana": fixtures / "sol_bundle.json",
    }
    p = mapping.get(q)
    return p if p and p.is_file() else None


def _nav_bar_html() -> str:
    return (
        '<nav style="display:flex;justify-content:space-between;align-items:center;'
        'margin-bottom:16px;padding:10px 14px;background:#ffffff;border:1px solid #e2e8f0;'
        'border-radius:10px;font-size:0.9rem;">'
        '<div><a href="/" style="font-weight:700;color:#0f172a;">Solana Token Diligence Agent</a></div>'
        '<div style="display:flex;gap:14px;">'
        '<a href="/">Home</a>'
        '<a href="/memo?token=BONK&amp;fixture=1">Fixture BONK</a>'
        '<a href="/memo?token=SOL&amp;fixture=1">Fixture SOL</a>'
        '<a href="/compare?a=BONK&amp;b=SOL&amp;fixture=1">Fixture Compare</a>'
        '<a href="/health">Health</a>'
        "</div></nav>"
    )


def _render_home_html() -> str:
    has_key = bool(os.environ.get("COINGECKO_API_KEY", "").strip())
    plan = os.environ.get("COINGECKO_PLAN", "pro").strip() or "pro"
    if has_key:
        status_html = (
            f'<div style="background:#ecfdf5;border:1px solid #a7f3d0;color:#065f46;'
            f'padding:10px 14px;border-radius:8px;margin-bottom:16px;">'
            f'Live mode ready: <code>COINGECKO_API_KEY</code> is set (plan: <code>{html.escape(plan)}</code>).</div>'
        )
    else:
        status_html = (
            '<div style="background:#fffbeb;border:1px solid #fde68a;color:#92400e;'
            'padding:10px 14px;border-radius:8px;margin-bottom:16px;">'
            '<code>COINGECKO_API_KEY</code> is not set. Live queries will return an actionable error; '
            'you can explore the offline fixture reports right now using the fixture links below.</div>'
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Solana Token Diligence Agent</title>
<style>
{_BASE_CSS}
.form-grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:16px; margin-bottom:20px; }}
input[type="text"] {{
  width:100%; padding:10px 12px; border:1px solid #cbd5e1; border-radius:8px; font-size:0.95rem; margin-bottom:10px;
}}
button {{
  background:#2563eb; color:#ffffff; border:none; border-radius:8px; padding:10px 16px;
  font-size:0.95rem; font-weight:600; cursor:pointer;
}}
button:hover {{ background:#1d4ed8; }}
label {{ display:block; font-size:0.85rem; font-weight:600; margin-bottom:4px; color:#334155; }}
</style>
</head>
<body>
<div class="container">
  {_nav_bar_html()}
  <header class="header-card">
    <div>
      <h1 style="margin:0;">Solana Token Diligence Agent</h1>
      <div class="token-sub">
        Traceable CoinGecko market + GeckoTerminal on-chain metrics + Solana JSON-RPC authority cross-check.
      </div>
    </div>
  </header>
  {_attribution_top_html()}
  {status_html}
  <div class="form-grid">
    <section class="card">
      <h2>Single Token Diligence Memo</h2>
      <form method="get" action="/memo">
        <label for="token">Ticker (e.g. BONK, JUP) or Solana Mint Address</label>
        <input id="token" name="token" type="text" placeholder="BONK or DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263" required>
        <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap;">
          <button type="submit">Generate Memo</button>
          <label style="display:inline-flex;align-items:center;gap:6px;margin:0;font-weight:400;">
            <input type="checkbox" name="nocache" value="1"> Bypass cache
          </label>
        </div>
      </form>
      <p class="muted" style="margin-top:12px;font-size:0.86rem;">
        Offline fixtures: <a href="/memo?token=BONK&amp;fixture=1">BONK Fixture Memo</a> ·
        <a href="/memo?token=SOL&amp;fixture=1">SOL Fixture Memo (partial data)</a>
      </p>
    </section>

    <section class="card">
      <h2>Two-Token Side-by-Side Comparison</h2>
      <form method="get" action="/compare">
        <label for="token_a">Token A (Ticker or Mint)</label>
        <input id="token_a" name="a" type="text" placeholder="BONK" required>
        <label for="token_b">Token B (Ticker or Mint)</label>
        <input id="token_b" name="b" type="text" placeholder="JUP" required>
        <button type="submit">Compare Tokens</button>
      </form>
      <p class="muted" style="margin-top:12px;font-size:0.86rem;">
        Offline fixture: <a href="/compare?a=BONK&amp;b=SOL&amp;fixture=1">Compare BONK vs SOL (Fixture)</a>
      </p>
    </section>
  </div>
  {_footer_html()}
</div>
</body>
</html>"""


def _render_error_html(title: str, message: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)} — Solana Token Diligence</title>
<style>{_BASE_CSS}</style>
</head>
<body>
<div class="container">
  {_nav_bar_html()}
  <section class="card" style="border-color:#fecaca;background:#fef2f2;">
    <h2 style="color:#991b1b;">{html.escape(title)}</h2>
    <p>{html.escape(message)}</p>
    <p><a href="/">Return to home</a> or view <a href="/memo?token=BONK&amp;fixture=1">offline BONK fixture memo</a>.</p>
  </section>
  {_footer_html()}
</div>
</body>
</html>"""


class DiligenceRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler for /, /memo, /compare, and /health."""

    default_use_cache: bool = True

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def _send_html(self, status: int, body: str) -> None:
        encoded = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _run_analysis(self, query: str, use_fixture: bool, use_cache: bool) -> AnalysisResult:
        if use_fixture:
            fpath = _resolve_fixture_path(query)
            if fpath is None:
                raise TokenResolutionError(
                    f"No offline fixture exists for {query!r}. Available fixtures: BONK, SOL."
                )
            bundle, log = load_bundle_from_fixture(fpath)
            return analyze_bundle(bundle, log)

        client = CoinGeckoClient.from_env(use_cache=use_cache)
        rpc = SolanaRpcClient()
        bundle, log = fetch_token_bundle(query, client, rpc)
        return analyze_bundle(bundle, log)

    def do_GET(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        params = urllib.parse.parse_qs(parsed.query)
        route = parsed.path.rstrip("/") or "/"

        if route == "/":
            self._send_html(HTTPStatus.OK, _render_home_html())
            return

        if route == "/health":
            has_key = bool(os.environ.get("COINGECKO_API_KEY", "").strip())
            plan = os.environ.get("COINGECKO_PLAN", "pro").strip() or "pro"
            self._send_json(
                HTTPStatus.OK,
                {
                    "status": "ok",
                    "api_key_configured": has_key,
                    "plan": plan,
                },
            )
            return

        use_fixture = (params.get("fixture", ["0"])[0] == "1")
        nocache = (params.get("nocache", ["0"])[0] == "1")
        use_cache = self.default_use_cache and not nocache

        if route == "/memo":
            token = (params.get("token", [""])[0] or "").strip()
            if not token:
                self._send_html(
                    HTTPStatus.BAD_REQUEST,
                    _render_error_html("Missing Token", "Provide a ?token= ticker or Solana mint address."),
                )
                return
            try:
                res = self._run_analysis(token, use_fixture=use_fixture, use_cache=use_cache)
                self._send_html(HTTPStatus.OK, render_html(res, nav_html=_nav_bar_html()))
            except MissingApiKeyError as exc:
                self._send_html(HTTPStatus.BAD_REQUEST, _render_error_html("API Key Not Configured", str(exc)))
            except ApiAuthError as exc:
                self._send_html(HTTPStatus.UNAUTHORIZED, _render_error_html("Authentication Error", str(exc)))
            except TokenResolutionError as exc:
                self._send_html(HTTPStatus.NOT_FOUND, _render_error_html("Token Not Found", str(exc)))
            except ConfigurationError as exc:
                self._send_html(HTTPStatus.BAD_REQUEST, _render_error_html("Configuration Error", str(exc)))
            return

        if route == "/compare":
            tok_a = (params.get("a", [""])[0] or "").strip()
            tok_b = (params.get("b", [""])[0] or "").strip()
            if not tok_a or not tok_b:
                self._send_html(
                    HTTPStatus.BAD_REQUEST,
                    _render_error_html("Missing Tokens", "Provide both ?a= and ?b= parameters to compare."),
                )
                return
            try:
                res_a = self._run_analysis(tok_a, use_fixture=use_fixture, use_cache=use_cache)
                res_b = self._run_analysis(tok_b, use_fixture=use_fixture, use_cache=use_cache)
                self._send_html(HTTPStatus.OK, render_compare_html(res_a, res_b, nav_html=_nav_bar_html()))
            except MissingApiKeyError as exc:
                self._send_html(HTTPStatus.BAD_REQUEST, _render_error_html("API Key Not Configured", str(exc)))
            except ApiAuthError as exc:
                self._send_html(HTTPStatus.UNAUTHORIZED, _render_error_html("Authentication Error", str(exc)))
            except TokenResolutionError as exc:
                self._send_html(HTTPStatus.NOT_FOUND, _render_error_html("Token Not Found", str(exc)))
            except ConfigurationError as exc:
                self._send_html(HTTPStatus.BAD_REQUEST, _render_error_html("Configuration Error", str(exc)))
            return

        self._send_html(
            HTTPStatus.NOT_FOUND,
            _render_error_html("Page Not Found", f"Unknown path: {route}"),
        )


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    use_cache: bool = True,
) -> ThreadingHTTPServer:
    """Create configured ThreadingHTTPServer without blocking forever."""
    class ConfiguredHandler(DiligenceRequestHandler):
        default_use_cache = use_cache

    return ThreadingHTTPServer((host, port), ConfiguredHandler)


def run_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    use_cache: bool = True,
) -> None:
    """Start the local diligence web server until interrupted."""
    server = create_server(host=host, port=port, use_cache=use_cache)
    print(f"Serving Solana Token Diligence UI at http://{host}:{server.server_port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down web server.")
    finally:
        server.server_close()
