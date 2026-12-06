"""Command-line interface for the Solana Token Diligence Agent."""

from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Sequence

from diligence.analyze import (
    AnalysisResult,
    analyze_bundle,
    fetch_token_bundle,
    format_verdict,
    load_bundle_from_fixture,
)
from diligence.client import (
    ApiAuthError,
    CoinGeckoClient,
    ConfigurationError,
    MissingApiKeyError,
    SourceLog,
)
from diligence.report import (
    render_compare_html,
    render_compare_markdown,
    render_html,
    render_markdown,
)
from diligence.resolve import TokenResolutionError
from diligence.solana_rpc import SolanaRpcClient
from diligence.web import run_server


def _load_dotenv(dotenv_path: Path | None = None) -> None:
    """Load key=value pairs from .env in cwd if present; existing env vars take precedence."""
    path = dotenv_path if dotenv_path is not None else (Path.cwd() / ".env")
    if not path.is_file():
        return
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        return
    for raw_line in content.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and (
            (val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")
        ):
            val = val[1:-1]
        if key and key not in os.environ:
            os.environ[key] = val


def _slugify(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip()).strip("-").lower()
    return cleaned or "token"


def _fixtures_dir() -> Path:
    pkg_fixtures = Path(__file__).resolve().parent.parent / "fixtures"
    if pkg_fixtures.is_dir():
        return pkg_fixtures
    return Path.cwd() / "fixtures"


def _write_outputs(
    out_dir: Path,
    stem: str,
    fmt: str,
    md_content: str | None,
    html_content: str | None,
) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    if fmt in ("md", "both") and md_content is not None:
        md_path = out_dir / f"{stem}.md"
        md_path.write_text(md_content, encoding="utf-8")
        written.append(md_path)
    if fmt in ("html", "both") and html_content is not None:
        html_path = out_dir / f"{stem}.html"
        html_path.write_text(html_content, encoding="utf-8")
        written.append(html_path)
    return written


def _print_summary(res: AnalysisResult, paths: list[Path]) -> None:
    print(f"{res.name} ({res.symbol}) [{res.mint}]")
    for warning in res.warnings:
        print(f"  Warning: {warning}")
    print(f"  Verdict: {format_verdict(res)}")
    for sub in res.subscores:
        sc = f"{sub.score:.1f}/100" if sub.score is not None else "insufficient data"
        print(f"  - {sub.title}: {sc}")
    for p in paths:
        print(f"  Wrote: {p}")


def _cmd_memo(args: argparse.Namespace) -> int:
    client = CoinGeckoClient.from_env(use_cache=not args.no_cache)
    rpc = SolanaRpcClient()
    bundle, log = fetch_token_bundle(args.token, client, rpc)
    res = analyze_bundle(bundle, log)

    slug = _slugify(args.token)
    md_text = render_markdown(res) if args.format in ("md", "both") else None
    html_text = render_html(res) if args.format in ("html", "both") else None
    written = _write_outputs(Path(args.out), f"{slug}-memo", args.format, md_text, html_text)
    _print_summary(res, written)
    return 0


def _cmd_compare(args: argparse.Namespace) -> int:
    client = CoinGeckoClient.from_env(use_cache=not args.no_cache)
    rpc = SolanaRpcClient()

    bundle_a, log_a = fetch_token_bundle(args.token_a, client, rpc)
    res_a = analyze_bundle(bundle_a, log_a)

    bundle_b, log_b = fetch_token_bundle(args.token_b, client, rpc)
    res_b = analyze_bundle(bundle_b, log_b)

    stem = f"compare-{_slugify(args.token_a)}-vs-{_slugify(args.token_b)}"
    md_text = render_compare_markdown(res_a, res_b) if args.format in ("md", "both") else None
    html_text = render_compare_html(res_a, res_b) if args.format in ("html", "both") else None
    written = _write_outputs(Path(args.out), stem, args.format, md_text, html_text)

    print(
        f"Compared {res_a.symbol} ({format_verdict(res_a)}) "
        f"vs {res_b.symbol} ({format_verdict(res_b)})"
    )
    for res in (res_a, res_b):
        for warning in res.warnings:
            print(f"  Warning ({res.symbol}): {warning}")
    for p in written:
        print(f"  Wrote: {p}")
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    fixtures = _fixtures_dir()
    bonk_path = fixtures / "bonk_bundle.json"
    sol_path = fixtures / "sol_bundle.json"
    if not bonk_path.is_file() or not sol_path.is_file():
        print(f"Error: fixture bundles not found in {fixtures}", file=sys.stderr)
        return 1

    out_dir = Path(args.out)
    bonk_bundle, bonk_log = load_bundle_from_fixture(bonk_path)
    bonk_res = analyze_bundle(bonk_bundle, bonk_log)
    bonk_written = _write_outputs(
        out_dir,
        "bonk-memo",
        args.format,
        render_markdown(bonk_res) if args.format in ("md", "both") else None,
        render_html(bonk_res) if args.format in ("html", "both") else None,
    )
    _print_summary(bonk_res, bonk_written)

    sol_bundle, sol_log = load_bundle_from_fixture(sol_path)
    sol_res = analyze_bundle(sol_bundle, sol_log)
    sol_written = _write_outputs(
        out_dir,
        "sol-memo",
        args.format,
        render_markdown(sol_res) if args.format in ("md", "both") else None,
        render_html(sol_res) if args.format in ("html", "both") else None,
    )
    _print_summary(sol_res, sol_written)

    cmp_written = _write_outputs(
        out_dir,
        "compare-bonk-vs-sol",
        args.format,
        render_compare_markdown(bonk_res, sol_res) if args.format in ("md", "both") else None,
        render_compare_html(bonk_res, sol_res) if args.format in ("html", "both") else None,
    )
    for p in cmp_written:
        print(f"  Wrote: {p}")
    return 0


def _cmd_ping(args: argparse.Namespace) -> int:
    client = CoinGeckoClient.from_env(use_cache=False)
    log = SourceLog()
    ping_res = client.get("/ping", source_log=log, raise_on_auth=True)
    if not ping_res.ok:
        print(
            f"Error: CoinGecko /ping failed (status={ping_res.status}): {ping_res.error}",
            file=sys.stderr,
        )
        return 1

    gecko_says = (ping_res.data or {}).get("gecko_says", "")
    print(f"CoinGecko /ping OK (plan={client.plan}, base={client.base_url}): {gecko_says}")

    key_res = client.get("/key", source_log=log, raise_on_auth=False)
    if key_res.ok and isinstance(key_res.data, dict):
        d = key_res.data
        plan_name = d.get("plan") or client.plan
        rpm = d.get("rate_limit_request_per_minute")
        used = d.get("current_total_monthly_calls")
        rem = d.get("current_remaining_monthly_calls")
        total = d.get("monthly_call_credit")
        print(
            f"CoinGecko /key summary: plan={plan_name}, rate_limit_rpm={rpm}, "
            f"monthly_used={used}, monthly_remaining={rem}, monthly_credit={total}"
        )
    else:
        print(
            f"CoinGecko /key summary unavailable (HTTP {key_res.status}; "
            "this is normal for Demo plans)."
        )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    run_server(host=args.host, port=args.port, use_cache=not args.no_cache)
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Construct top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="python3 -m diligence",
        description="Solana Token Diligence Agent backed by CoinGecko API and Solana RPC.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_memo = sub.add_parser("memo", help="Generate Markdown and HTML diligence memo for a token.")
    p_memo.add_argument("token", help="Token ticker (e.g. BONK) or Solana mint address.")
    p_memo.add_argument("--format", choices=["md", "html", "both"], default="both")
    p_memo.add_argument("--out", default="out", help="Output directory (default: out).")
    p_memo.add_argument("--no-cache", action="store_true", help="Bypass 120s disk cache.")
    p_memo.set_defaults(func=_cmd_memo)

    p_cmp = sub.add_parser("compare", help="Generate side-by-side comparison of two Solana tokens.")
    p_cmp.add_argument("token_a", help="First ticker or Solana mint address.")
    p_cmp.add_argument("token_b", help="Second ticker or Solana mint address.")
    p_cmp.add_argument("--format", choices=["md", "html", "both"], default="both")
    p_cmp.add_argument("--out", default="out", help="Output directory (default: out).")
    p_cmp.add_argument("--no-cache", action="store_true", help="Bypass 120s disk cache.")
    p_cmp.set_defaults(func=_cmd_compare)

    p_demo = sub.add_parser("demo", help="Run offline demo from fixtures/ without an API key.")
    p_demo.add_argument("--format", choices=["md", "html", "both"], default="both")
    p_demo.add_argument("--out", default="out/demo", help="Output directory (default: out/demo).")
    p_demo.set_defaults(func=_cmd_demo)

    p_ping = sub.add_parser("ping", help="Verify COINGECKO_API_KEY via /ping and /key.")
    p_ping.set_defaults(func=_cmd_ping)

    p_serve = sub.add_parser("serve", help="Start local web UI server.")
    p_serve.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1).")
    p_serve.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765).")
    p_serve.add_argument("--no-cache", action="store_true", help="Bypass 120s disk cache.")
    p_serve.set_defaults(func=_cmd_serve)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint returning exit status without leaking tracebacks on user/API errors."""
    _load_dotenv()
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (MissingApiKeyError, ConfigurationError, ApiAuthError, TokenResolutionError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
