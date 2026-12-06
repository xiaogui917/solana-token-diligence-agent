"""Markdown and self-contained HTML (+ inline SVG) memo and comparison renderers."""

from __future__ import annotations

import html
import urllib.parse
from dataclasses import dataclass
from typing import Any

from diligence.analyze import (
    NOT_AVAILABLE,
    AnalysisResult,
    OhlcvPoint,
    SubScore,
    format_number,
    format_pct,
    format_price,
    format_usd,
    format_verdict,
)
from diligence.client import SourceEntry, SourceLog


def _esc(val: Any) -> str:
    """HTML-escape any dynamic string safely."""
    return html.escape(str(val if val is not None else ""), quote=True)


def _safe_http_url(url: str | None) -> str | None:
    """Allow only http:// or https:// URLs with a valid host and no whitespace."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if not cleaned or any(ch.isspace() for ch in cleaned):
        return None
    low = cleaned.lower()
    if not (low.startswith("https://") or low.startswith("http://")):
        return None
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return None
    return cleaned


def _md_escape(val: Any) -> str:
    """Escape Markdown syntax characters and flatten newlines in untrusted strings."""
    text = "" if val is None else str(val)
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = text.replace("\\", "\\\\")
    for ch in ("`", "*", "_", "[", "]", "<", ">", "|"):
        text = text.replace(ch, f"\\{ch}")
    return text


def _md_code(val: Any) -> str:
    """Format untrusted value as an inline Markdown code span safely inside tables."""
    text = "" if val is None else str(val)
    text = text.replace("\r\n", " ").replace("\n", " ").replace("\r", " ")
    text = text.replace("`", "'").replace("|", "/")
    return f"`{text}`"


def _md_link(label: str, url: str | None, escape_label: bool = True) -> str:
    """Emit a Markdown link only for safe http(s) URLs; otherwise emit plain text."""
    text = _md_escape(label) if escape_label else label
    safe = _safe_http_url(url)
    if not safe:
        return text
    safe_md = (
        safe.replace("(", "%28")
        .replace(")", "%29")
        .replace("<", "%3C")
        .replace(">", "%3E")
    )
    return f"[{text}]({safe_md})"


def _ref_tag(ref: str) -> str:
    if not ref:
        return ""
    parts = [f"[{p.strip()}]" for p in ref.split(",") if p.strip()]
    return " " + "".join(parts) if parts else ""


def _ref_html(ref: str) -> str:
    if not ref:
        return ""
    tags = []
    for p in ref.split(","):
        key = p.strip()
        if key:
            tags.append(f'<a class="src-ref" href="#source-{_esc(key)}">[{_esc(key)}]</a>')
    return " " + " ".join(tags) if tags else ""


def _short_addr(addr: str) -> str:
    if len(addr) <= 14:
        return addr
    return f"{addr[:6]}...{addr[-4:]}"


def _band_css_class(band: str) -> str:
    low = band.lower()
    if "lower" in low:
        return "band-lower"
    if "moderate" in low:
        return "band-moderate"
    if "elevated" in low:
        return "band-elevated"
    if "high" in low:
        return "band-high"
    return "band-na"


def _status_badge_class(status: str) -> str:
    if status.startswith("AGREE"):
        return "badge-ok"
    if status.startswith("DISAGREE"):
        return "badge-danger"
    return "badge-warn"


def _render_price_svg(points: list[OhlcvPoint]) -> str:
    """Render inline SVG price polyline chart from oldest-to-newest closes."""
    if len(points) < 2:
        return f'<div class="empty-box">{_esc(NOT_AVAILABLE)} (insufficient OHLCV points)</div>'

    width, height = 760, 220
    pad_left, pad_right, pad_top, pad_bottom = 66, 20, 20, 34
    plot_w = width - pad_left - pad_right
    plot_h = height - pad_top - pad_bottom

    closes = [p.close for p in points]
    min_p = min(closes)
    max_p = max(closes)
    span = max_p - min_p
    if span <= 0:
        span = max(min_p * 0.05, 1e-12)

    coords: list[tuple[float, float]] = []
    n = len(points)
    for idx, pt in enumerate(points):
        x = pad_left + (idx / max(n - 1, 1)) * plot_w
        norm = (pt.close - min_p) / span
        y = pad_top + plot_h - norm * plot_h
        coords.append((x, y))

    polyline_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
    area_pts = (
        f"{coords[0][0]:.1f},{pad_top + plot_h:.1f} "
        + polyline_pts
        + f" {coords[-1][0]:.1f},{pad_top + plot_h:.1f}"
    )

    up = closes[-1] >= closes[0]
    stroke_color = "#10b981" if up else "#ef4444"
    fill_color = "rgba(16, 185, 129, 0.14)" if up else "rgba(239, 68, 68, 0.14)"

    mid_p = (min_p + max_p) / 2.0
    start_lbl = _esc(points[0].date_str)
    end_lbl = _esc(points[-1].date_str)
    mid_lbl = _esc(points[len(points) // 2].date_str)

    return (
        f'<svg class="price-svg" viewBox="0 0 {width} {height}" role="img" '
        f'aria-label="Token close price chart">\n'
        f'  <line x1="{pad_left}" y1="{pad_top}" x2="{width - pad_right}" y2="{pad_top}" stroke="#e2e8f0" stroke-dasharray="3,3"/>\n'
        f'  <line x1="{pad_left}" y1="{pad_top + plot_h/2:.1f}" x2="{width - pad_right}" y2="{pad_top + plot_h/2:.1f}" stroke="#e2e8f0" stroke-dasharray="3,3"/>\n'
        f'  <line x1="{pad_left}" y1="{pad_top + plot_h}" x2="{width - pad_right}" y2="{pad_top + plot_h}" stroke="#cbd5e1"/>\n'
        f'  <polygon points="{area_pts}" fill="{fill_color}"/>\n'
        f'  <polyline fill="none" stroke="{stroke_color}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" points="{polyline_pts}"/>\n'
        f'  <circle cx="{coords[-1][0]:.1f}" cy="{coords[-1][1]:.1f}" r="3.5" fill="{stroke_color}"/>\n'
        f'  <text x="{pad_left - 8}" y="{pad_top + 4}" text-anchor="end" font-size="11" fill="#64748b">{_esc(format_price(max_p))}</text>\n'
        f'  <text x="{pad_left - 8}" y="{pad_top + plot_h/2 + 4:.1f}" text-anchor="end" font-size="11" fill="#64748b">{_esc(format_price(mid_p))}</text>\n'
        f'  <text x="{pad_left - 8}" y="{pad_top + plot_h + 4}" text-anchor="end" font-size="11" fill="#64748b">{_esc(format_price(min_p))}</text>\n'
        f'  <text x="{pad_left}" y="{height - 8}" text-anchor="start" font-size="11" fill="#64748b">{start_lbl}</text>\n'
        f'  <text x="{pad_left + plot_w/2:.1f}" y="{height - 8}" text-anchor="middle" font-size="11" fill="#64748b">{mid_lbl}</text>\n'
        f'  <text x="{width - pad_right}" y="{height - 8}" text-anchor="end" font-size="11" fill="#64748b">{end_lbl}</text>\n'
        f"</svg>"
    )


def _render_holder_bars_html(distribution: dict[str, float | None], ref: str) -> str:
    buckets = [
        ("Top 10 wallets", distribution.get("top_10"), "#ef4444"),
        ("Ranks 11-20", distribution.get("11_20"), "#f59e0b"),
        ("Ranks 21-40", distribution.get("21_40"), "#3b82f6"),
        ("Remaining holders", distribution.get("rest"), "#10b981"),
    ]
    if all(v is None for _, v, _ in buckets):
        return f'<div class="empty-box">{_esc(NOT_AVAILABLE)}</div>'

    rows_html = []
    for label, pct, color in buckets:
        if pct is None:
            rows_html.append(
                f'<div class="bar-row"><span class="bar-label">{_esc(label)}</span>'
                f'<span class="bar-val muted">{_esc(NOT_AVAILABLE)}</span></div>'
            )
            continue
        w = max(0.0, min(100.0, pct))
        rows_html.append(
            f'<div class="bar-row">'
            f'  <span class="bar-label">{_esc(label)}</span>'
            f'  <div class="bar-track"><div class="bar-fill" style="width:{w:.2f}%;background:{color}"></div></div>'
            f'  <span class="bar-val">{pct:.2f}%{_ref_html(ref)}</span>'
            f"</div>"
        )
    return '<div class="bar-chart">' + "\n".join(rows_html) + "</div>"


# ---------------------------------------------------------------------------
# Markdown Renderer
# ---------------------------------------------------------------------------


def render_markdown(res: AnalysisResult) -> str:
    """Render a complete traceable diligence memo in GitHub-Flavored Markdown."""
    lines: list[str] = []
    lines.append(f"# Token Diligence Memo: {_md_escape(res.name)} ({_md_escape(res.symbol)})")
    lines.append("")
    if res.is_fixture:
        lines.append(
            "> **FIXTURE DATA**: Generated from synthetic offline fixture data for demonstration/testing, not live market quotes."
        )
        lines.append("")
    for warning in res.warnings:
        lines.append(f"> **WARNING**: {_md_escape(warning)}")
    if res.warnings:
        lines.append("")

    lines.append(
        f"- **Mint Address**: {_md_link(_md_code(res.mint), res.solscan_token_url, escape_label=False)}"
    )
    lines.append(
        f"- **CoinGecko Coin ID**: {_md_code(res.coin_id)}"
        if res.coin_id
        else f"- **CoinGecko Coin ID**: {NOT_AVAILABLE}"
    )
    lines.append(f"- **Fetched At (UTC)**: {_md_code(res.fetched_at)}")
    lines.append(
        f"- **Resolution Method**: {_md_code(res.resolution_method)}{_ref_tag(res.resolution_ref)}"
    )
    lines.append("")

    # Attribution near data
    lines.append(
        "_Data provided by [CoinGecko](https://www.coingecko.com) · "
        "On-chain data provided by [GeckoTerminal](https://www.geckoterminal.com)_"
    )
    lines.append("")

    # Verdict
    lines.append(f"## Verdict: {_md_escape(format_verdict(res))}")
    lines.append("")
    lines.append("| Metric | Value | Source |")
    lines.append("|---|---|---|")
    lines.append(
        f"| Spot Price | {_md_escape(res.price_usd.display)} | {_ref_tag(res.price_usd.source_ref).strip() or '-'} |"
    )
    lines.append(
        f"| 24h Change | {_md_escape(res.price_change_24h_pct.display)} | {_ref_tag(res.price_change_24h_pct.source_ref).strip() or '-'} |"
    )
    lines.append(
        f"| Market Cap | {_md_escape(res.market_cap_usd.display)} | {_ref_tag(res.market_cap_usd.source_ref).strip() or '-'} |"
    )
    lines.append(
        f"| Fully Diluted Valuation (FDV) | {_md_escape(res.fdv_usd.display)} | {_ref_tag(res.fdv_usd.source_ref).strip() or '-'} |"
    )
    lines.append(
        f"| 24h Volume | {_md_escape(res.volume_24h_usd.display)} | {_ref_tag(res.volume_24h_usd.source_ref).strip() or '-'} |"
    )
    lines.append(
        f"| Total DEX Pool Reserve | {_md_escape(res.total_reserve_usd.display)} | {_ref_tag(res.total_reserve_usd.source_ref).strip() or '-'} |"
    )
    lines.append(
        f"| Total Supply | {_md_escape(res.total_supply_ui.display)} | {_ref_tag(res.total_supply_ui.source_ref).strip() or '-'} |"
    )
    lines.append(
        f"| CoinGecko Rank | {_md_escape(res.market_cap_rank.display)} | {_ref_tag(res.market_cap_rank.source_ref).strip() or '-'} |"
    )
    lines.append("")

    # Sub-Scores
    lines.append("## Risk Sub-Scores (0-100, 100 = Lowest Risk)")
    lines.append("")
    for sub in res.subscores:
        score_str = f"{sub.score:.1f}/100" if sub.score is not None else "insufficient data"
        lines.append(f"### {_md_escape(sub.title)}: {score_str}")
        lines.append(f"{_md_escape(sub.explanation)}")
        lines.append("")
        for inp in sub.inputs:
            lines.append(f"- {_md_escape(inp.label)}: **{_md_escape(inp.display)}**{_ref_tag(inp.source_ref)}")
        lines.append("")

    # Volatility & Price History
    lines.append("## Market Volatility & OHLCV Summary")
    lines.append("")
    if res.ohlcv_points:
        lines.append(
            f"- Interval: {_md_code(res.ohlcv_interval or '1d')} ({len(res.ohlcv_points)} candles, "
            f"{res.ohlcv_points[0].date_str} to {res.ohlcv_points[-1].date_str}){_ref_tag(res.ohlcv_ref)}"
        )
        lines.append(
            f"- Annualized Realized Volatility: **{format_pct(res.annualized_vol_pct)}**"
            f"{_ref_tag(res.ohlcv_ref)}"
        )
        lines.append(
            f"- Max Drawdown: **{format_pct(res.max_drawdown_pct)}**{_ref_tag(res.ohlcv_ref)}"
        )
        lines.append(
            f"- Window Return: **{format_pct(res.period_change_pct, signed=True)}**"
            f"{_ref_tag(res.ohlcv_ref)}"
        )
    else:
        lines.append(f"- OHLCV price history: {NOT_AVAILABLE}")
    lines.append(
        f"- 24h Turnover (Volume / MCap): **{format_pct(res.turnover_24h_pct)}**"
        f"{_ref_tag(', '.join(dict.fromkeys(r for r in [res.volume_24h_usd.source_ref, res.market_cap_usd.source_ref] if r)) if res.turnover_24h_pct is not None else '')}"
    )
    lines.append("")

    # Liquidity Pools
    lines.append("## Liquidity Pools")
    lines.append("")
    if res.pools:
        lines.append(
            "| Pool | DEX | Reserve USD | 24h Volume | 24h Buys / Sells | Age (days) | Explorer | Source |"
        )
        lines.append("|---|---|---|---|---|---|---|---|")
        for p in res.pools[:10]:
            bs = (
                f"{p.buys_24h:,} / {p.sells_24h:,}"
                if p.buys_24h is not None and p.sells_24h is not None
                else NOT_AVAILABLE
            )
            age_s = f"{p.age_days:.1f}" if p.age_days is not None else NOT_AVAILABLE
            lines.append(
                f"| {_md_escape(p.name)} | {_md_code(p.dex)} | {format_usd(p.reserve_usd)} | "
                f"{format_usd(p.volume_24h_usd)} | {bs} | {age_s} | "
                f"{_md_link('Solscan', p.solscan_url)} | {_ref_tag(p.source_ref).strip() or '-'} |"
            )
    else:
        lines.append(f"Liquidity pools: {NOT_AVAILABLE}")
    lines.append("")

    # Holders
    lines.append("## Holder Concentration & Trend")
    lines.append("")
    lines.append(
        f"- Total Holders: **{format_number(res.holder_count)}**"
        f"{_ref_tag(res.holder_count_ref)}"
    )
    if len(res.holders_chart) >= 2 and res.holder_trend_delta is not None:
        lines.append(
            f"- 30d Holder Trend: **{res.holders_chart[0][1]:,}** ({_md_escape(res.holders_chart[0][0])}) -> "
            f"**{res.holders_chart[-1][1]:,}** ({_md_escape(res.holders_chart[-1][0])}) "
            f"(`{res.holder_trend_delta:+,}`, `{res.holder_trend_pct:+.2f}%`)"
            f"{_ref_tag(res.holders_chart_ref)}"
        )
    else:
        lines.append(f"- 30d Holder Trend: {NOT_AVAILABLE}")
    lines.append(
        f"- Distribution: Top 10 = **{format_pct(res.distribution.get('top_10'))}**, "
        f"11-20 = **{format_pct(res.distribution.get('11_20'))}**, "
        f"21-40 = **{format_pct(res.distribution.get('21_40'))}**, "
        f"Rest = **{format_pct(res.distribution.get('rest'))}**"
        f"{_ref_tag(res.distribution_ref)}"
    )
    lines.append("")
    if res.top_holders:
        lines.append("| Rank | Holder Address | Label | Share (%) | Value (USD) | Source |")
        lines.append("|---|---|---|---|---|---|")
        for h in res.top_holders[:10]:
            lbl = _md_escape(h.label) if h.label else "-"
            addr_link = _md_link(
                _md_code(_short_addr(h.address)), h.solscan_url, escape_label=False
            )
            lines.append(
                f"| {h.rank} | {addr_link} | {lbl} | "
                f"{format_pct(h.percentage)} | {format_usd(h.value_usd)} | "
                f"{_ref_tag(h.source_ref).strip() or '-'} |"
            )
    else:
        lines.append(f"Top holders table: {NOT_AVAILABLE}")
    lines.append("")

    # Security & Solana RPC Cross-Check
    lines.append("## Security & Solana JSON-RPC Cross-Check")
    lines.append("")
    cc = res.cross_check
    lines.append("| Authority / Check | CoinGecko Info | Solana RPC | Cross-Check Status | Sources |")
    lines.append("|---|---|---|---|---|")
    lines.append(
        f"| Mint Authority | {_md_escape(cc.cg_mint_authority)} | {_md_escape(cc.rpc_mint_authority)} | **{_md_escape(cc.mint_status)}** | "
        f"{_ref_tag(', '.join(r for r in [cc.cg_ref, cc.rpc_ref] if r)).strip() or '-'} |"
    )
    lines.append(
        f"| Freeze Authority | {_md_escape(cc.cg_freeze_authority)} | {_md_escape(cc.rpc_freeze_authority)} | **{_md_escape(cc.freeze_status)}** | "
        f"{_ref_tag(', '.join(r for r in [cc.cg_ref, cc.rpc_ref] if r)).strip() or '-'} |"
    )
    lines.append("")
    lines.append(
        f"- Honeypot Flag: **{_md_escape(res.is_honeypot) if res.is_honeypot is not None else NOT_AVAILABLE}**{_ref_tag(res.honeypot_ref)}"
    )
    lines.append(
        f"- GeckoTerminal Score (`gt_score`): **"
        f"{f'{res.gt_score:.2f}/100' if res.gt_score is not None else NOT_AVAILABLE}**"
        f"{_ref_tag(res.gt_score_ref)}"
    )
    lines.append(
        f"- Developer Holding %: **{format_pct(res.developer_holding_pct)}**"
        f"{_ref_tag(res.dev_holding_ref)}"
    )
    if res.rpc_info and res.rpc_info.available:
        rpc_refs = ", ".join(res.rpc_info.source_refs or [])
        lines.append(
            f"- Solana RPC Context: owner {_md_code(res.rpc_info.owner)}, decimals `{res.rpc_info.decimals}`, "
            f"supply {_md_code(res.rpc_info.token_supply_ui or res.rpc_info.supply_raw)}, slot `{res.rpc_info.slot}`"
            f"{_ref_tag(rpc_refs)}"
        )
    else:
        err = res.rpc_info.error if res.rpc_info else "RPC unavailable"
        lines.append(f"- Solana RPC Context: RPC unavailable ({_md_escape(err)})")
    lines.append("")

    # Comparables
    lines.append("## Category Comparables")
    lines.append("")
    if res.comparables:
        cat_lbl = _md_escape(res.category_name or res.category_id or "Category")
        rung_suffix = f" (priority rung {res.category_rung})" if res.category_rung is not None else ""
        lines.append(f"Category chosen: {cat_lbl}{rung_suffix}{_ref_tag(res.comparables_ref)}")
        lines.append("")
        lines.append(f"Peers in **{cat_lbl}** (by market cap){_ref_tag(res.comparables_ref)}:")
        lines.append("")
        lines.append("| Symbol | Name | Rank | Price (USD) | Market Cap | 24h Change | Source |")
        lines.append("|---|---|---|---|---|---|---|")
        for peer in res.comparables:
            rk = f"#{peer.market_cap_rank}" if peer.market_cap_rank is not None else NOT_AVAILABLE
            lines.append(
                f"| {_md_escape(peer.symbol)} | {_md_escape(peer.name)} | {rk} | {format_price(peer.price_usd)} | "
                f"{format_usd(peer.market_cap_usd)} | {format_pct(peer.price_change_24h_pct, signed=True)} | "
                f"{_ref_tag(peer.source_ref).strip() or '-'} |"
            )
    else:
        lines.append(_md_escape(res.comparables_note or NOT_AVAILABLE))
    lines.append("")

    # What would change
    lines.append("## What Would Change This Assessment")
    lines.append("")
    for item in res.what_would_change:
        lines.append(f"- {_md_escape(item)}")
    lines.append("")

    # Source Appendix
    lines.append("## Source appendix")
    lines.append("")
    lines.append("| Key | Source | Endpoint | HTTP Status | Fetched At (UTC) | Notes |")
    lines.append("|---|---|---|---|---|---|")
    for s in res.source_log.entries:
        notes = s.note or ("cached" if s.cached else "live")
        lines.append(
            f"| {_md_escape(s.key)} | {_md_escape(s.source)} | {_md_code(s.endpoint)} | {_md_escape(s.status)} | {_md_code(s.fetched_at)} | {_md_escape(notes)} |"
        )
    lines.append("")

    # Attribution & disclaimer
    lines.append("## Sources & attribution")
    lines.append("")
    lines.append("- [Data provided by CoinGecko](https://www.coingecko.com)")
    lines.append("- [On-chain data provided by GeckoTerminal](https://www.geckoterminal.com)")
    lines.append("- [Powered by CoinGecko API](https://www.coingecko.com/en/api/)")
    lines.append("")
    lines.append("_Research aid only, not financial advice._")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# HTML Renderer (Self-Contained)
# ---------------------------------------------------------------------------

_BASE_CSS = """
:root {
  --bg: #f8fafc;
  --card: #ffffff;
  --text: #0f172a;
  --muted: #64748b;
  --border: #e2e8f0;
  --accent: #2563eb;
  --ok: #059669;
  --ok-bg: #ecfdf5;
  --warn: #d97706;
  --warn-bg: #fffbeb;
  --elev: #ea580c;
  --elev-bg: #fff7ed;
  --danger: #dc2626;
  --danger-bg: #fef2f2;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.5;
}
.container { max-width: 1120px; margin: 0 auto; padding: 24px 20px 48px; }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
code, .mono { font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; font-size: 0.9em; }
.fixture-banner {
  background: #fef3c7; border: 1px solid #f59e0b; color: #92400e;
  padding: 10px 14px; border-radius: 8px; margin-bottom: 16px; font-weight: 600; font-size: 0.92rem;
}
.header-card {
  background: var(--card); border: 1px solid var(--border); border-radius: 14px;
  padding: 20px 24px; margin-bottom: 18px;
  display: flex; flex-wrap: wrap; justify-content: space-between; gap: 16px; align-items: center;
}
.token-id { display: flex; align-items: center; gap: 14px; }
.token-logo { width: 48px; height: 48px; border-radius: 50%; object-fit: cover; border: 1px solid var(--border); }
.token-title h1 { margin: 0; font-size: 1.55rem; }
.token-sub { color: var(--muted); font-size: 0.9rem; margin-top: 4px; }
.price-block { text-align: right; }
.price-main { font-size: 1.7rem; font-weight: 700; }
.pos { color: var(--ok); font-weight: 600; }
.neg { color: var(--danger); font-weight: 600; }
.attr-strip {
  font-size: 0.85rem; color: var(--muted); margin: 0 0 18px;
  display: flex; flex-wrap: wrap; gap: 12px; align-items: center;
}
.verdict-banner {
  border-radius: 12px; padding: 16px 20px; margin-bottom: 18px;
  display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: 12px;
  border: 1px solid var(--border);
}
.band-lower { background: var(--ok-bg); border-color: #a7f3d0; color: #065f46; }
.band-moderate { background: var(--warn-bg); border-color: #fde68a; color: #92400e; }
.band-elevated { background: var(--elev-bg); border-color: #fed7aa; color: #9a3412; }
.band-high { background: var(--danger-bg); border-color: #fecaca; color: #991b1b; }
.band-na { background: #f1f5f9; border-color: #cbd5e1; color: #334155; }
.verdict-score { font-size: 1.6rem; font-weight: 800; }
.kpi-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr));
  gap: 12px; margin-bottom: 20px;
}
.kpi-card {
  background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px;
}
.kpi-label { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); }
.kpi-val { font-size: 1.12rem; font-weight: 700; margin-top: 4px; }
.subscore-grid {
  display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 14px; margin-bottom: 22px;
}
.card {
  background: var(--card); border: 1px solid var(--border); border-radius: 12px;
  padding: 18px 20px; margin-bottom: 18px;
}
.card h2 { margin: 0 0 12px; font-size: 1.12rem; }
.sub-card {
  background: var(--card); border: 1px solid var(--border); border-radius: 12px; padding: 16px;
}
.sub-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.sub-title { font-weight: 700; font-size: 1rem; }
.score-pill {
  padding: 3px 10px; border-radius: 999px; font-size: 0.85rem; font-weight: 700;
  background: #e2e8f0; color: #0f172a;
}
.meter { height: 7px; background: #e2e8f0; border-radius: 999px; overflow: hidden; margin-bottom: 10px; }
.meter-fill { height: 100%; background: var(--accent); border-radius: 999px; }
.sub-exp { font-size: 0.9rem; color: #334155; margin: 0 0 10px; }
.sub-inputs { list-style: none; padding: 0; margin: 0; font-size: 0.86rem; }
.sub-inputs li { padding: 3px 0; border-top: 1px dashed #f1f5f9; display: flex; justify-content: space-between; gap: 8px; }
.src-ref { font-size: 0.78rem; color: #475569; font-weight: 600; }
.table-wrap { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
th, td { text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--border); white-space: nowrap; }
th { font-size: 0.78rem; text-transform: uppercase; letter-spacing: 0.04em; color: var(--muted); background: #f8fafc; }
td.wrap { white-space: normal; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: 0.8rem; font-weight: 700; }
.badge-ok { background: var(--ok-bg); color: var(--ok); }
.badge-warn { background: var(--warn-bg); color: var(--warn); }
.badge-danger { background: var(--danger-bg); color: var(--danger); }
.price-svg { width: 100%; height: auto; display: block; }
.bar-chart { display: flex; flex-direction: column; gap: 8px; margin-bottom: 14px; }
.bar-row { display: grid; grid-template-columns: 150px 1fr 110px; gap: 10px; align-items: center; font-size: 0.88rem; }
.bar-track { height: 12px; background: #e2e8f0; border-radius: 6px; overflow: hidden; }
.bar-fill { height: 100%; border-radius: 6px; }
.bar-val { text-align: right; font-weight: 600; }
.empty-box { padding: 14px; background: #f8fafc; border: 1px dashed #cbd5e1; border-radius: 8px; color: var(--muted); }
.muted { color: var(--muted); }
.footer {
  margin-top: 28px; padding-top: 16px; border-top: 1px solid var(--border);
  font-size: 0.85rem; color: var(--muted); display: flex; flex-wrap: wrap; justify-content: space-between; gap: 10px;
}
"""


def _attribution_top_html() -> str:
    return (
        '<div class="attr-strip">'
        '<span><a href="https://www.coingecko.com" target="_blank" rel="noopener">Data provided by CoinGecko</a></span>'
        "<span>·</span>"
        '<span><a href="https://www.geckoterminal.com" target="_blank" rel="noopener">On-chain data provided by GeckoTerminal</a></span>'
        "</div>"
    )


def _footer_html() -> str:
    return (
        '<footer class="footer">'
        "<div>"
        '<a href="https://www.coingecko.com" target="_blank" rel="noopener">Data provided by CoinGecko</a> · '
        '<a href="https://www.geckoterminal.com" target="_blank" rel="noopener">On-chain data provided by GeckoTerminal</a> · '
        '<a href="https://www.coingecko.com/en/api/" target="_blank" rel="noopener">Powered by CoinGecko API</a>'
        "</div>"
        "<div>Research aid only, not financial advice.</div>"
        "</footer>"
    )


def _render_subscore_card_html(sub: SubScore) -> str:
    if sub.score is not None:
        pill = f"{sub.score:.1f}/100"
        pct = max(0.0, min(100.0, sub.score))
        color = (
            "#059669"
            if sub.score >= 75
            else ("#d97706" if sub.score >= 55 else ("#ea580c" if sub.score >= 35 else "#dc2626"))
        )
    else:
        pill = "Insufficient data"
        pct = 0.0
        color = "#94a3b8"

    inputs_html = "\n".join(
        f"<li><span>{_esc(inp.label)}</span><span><strong>{_esc(inp.display)}</strong>{_ref_html(inp.source_ref)}</span></li>"
        for inp in sub.inputs
    )
    return (
        f'<div class="sub-card">\n'
        f'  <div class="sub-head"><span class="sub-title">{_esc(sub.title)}</span>'
        f'  <span class="score-pill">{_esc(pill)}</span></div>\n'
        f'  <div class="meter"><div class="meter-fill" style="width:{pct:.1f}%;background:{color}"></div></div>\n'
        f'  <p class="sub-exp">{_esc(sub.explanation)}</p>\n'
        f'  <ul class="sub-inputs">{inputs_html}</ul>\n'
        f"</div>"
    )


def _render_source_appendix_html(entries: list[SourceEntry]) -> str:
    rows = []
    for s in entries:
        notes = s.note or ("cached" if s.cached else "live")
        rows.append(
            f'<tr id="source-{_esc(s.key)}">'
            f"<td><strong>{_esc(s.key)}</strong></td>"
            f"<td>{_esc(s.source)}</td>"
            f'<td class="mono wrap">{_esc(s.endpoint)}</td>'
            f"<td>{_esc(s.status)}</td>"
            f'<td class="mono">{_esc(s.fetched_at)}</td>'
            f'<td class="wrap">{_esc(notes)}</td>'
            f"</tr>"
        )
    return (
        '<section class="card"><h2>Source appendix</h2>'
        '<div class="table-wrap"><table>'
        "<thead><tr><th>Key</th><th>Source</th><th>Endpoint</th><th>HTTP Status</th><th>Fetched At (UTC)</th><th>Notes</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></div></section>"
    )


def render_html(res: AnalysisResult, nav_html: str = "") -> str:
    """Render a self-contained HTML diligence report with inline CSS and SVG."""
    safe_img = _safe_http_url(res.image_url)
    img_html = (
        f'<img class="token-logo" src="{_esc(safe_img)}" alt="{_esc(res.symbol)} logo">'
        if safe_img
        else ""
    )
    chg_cls = ""
    if res.price_change_24h_pct.value is not None:
        chg_cls = "pos" if res.price_change_24h_pct.value >= 0 else "neg"

    fixture_banner = (
        '<div class="fixture-banner">FIXTURE DATA — Synthetic offline bundle for demonstration and testing, not live quotes.</div>'
        if res.is_fixture
        else ""
    )
    warnings_banner = "".join(
        f'<div class="fixture-banner" style="background:#fff7ed;border-color:#fb923c;color:#9a3412;">{_esc(w)}</div>'
        for w in res.warnings
    )

    if res.scored_pillars >= 3 and res.composite_score is not None:
        comp_display = f"{res.composite_score:.1f}/100 (based on {res.scored_pillars}/{res.total_pillars} pillars)"
    else:
        comp_display = f"Insufficient data (based on {res.scored_pillars}/{res.total_pillars} pillars)"
    band_cls = _band_css_class(res.verdict_band)

    # Pools table
    if res.pools:
        pool_rows = []
        for p in res.pools[:10]:
            bs = (
                f"{p.buys_24h:,} / {p.sells_24h:,}"
                if p.buys_24h is not None and p.sells_24h is not None
                else NOT_AVAILABLE
            )
            age_s = f"{p.age_days:.1f}d" if p.age_days is not None else NOT_AVAILABLE
            safe_pool_url = _safe_http_url(p.solscan_url)
            explorer_cell = (
                f'<a href="{_esc(safe_pool_url)}" target="_blank" rel="noopener">Solscan</a>'
                if safe_pool_url
                else "Solscan"
            )
            pool_rows.append(
                "<tr>"
                f"<td>{_esc(p.name)}</td>"
                f'<td class="mono">{_esc(p.dex)}</td>'
                f"<td>{_esc(format_usd(p.reserve_usd))}</td>"
                f"<td>{_esc(format_usd(p.volume_24h_usd))}</td>"
                f"<td>{_esc(bs)}</td>"
                f"<td>{_esc(age_s)}</td>"
                f"<td>{explorer_cell}</td>"
                f"<td>{_ref_html(p.source_ref) or '-'}</td>"
                "</tr>"
            )
        pools_html = (
            '<div class="table-wrap"><table>'
            "<thead><tr><th>Pool</th><th>DEX</th><th>Reserve USD</th><th>24h Volume</th><th>Buys / Sells</th><th>Age</th><th>Explorer</th><th>Source</th></tr></thead>"
            f"<tbody>{''.join(pool_rows)}</tbody></table></div>"
        )
    else:
        pools_html = f'<div class="empty-box">{_esc(NOT_AVAILABLE)}</div>'

    # Holders section
    if len(res.holders_chart) >= 2 and res.holder_trend_delta is not None:
        trend_html = (
            f"<p><strong>30d Holder Count Trend:</strong> {res.holders_chart[0][1]:,} ({_esc(res.holders_chart[0][0])}) "
            f"&rarr; {res.holders_chart[-1][1]:,} ({_esc(res.holders_chart[-1][0])}) "
            f"<strong>({res.holder_trend_delta:+,} / {res.holder_trend_pct:+.2f}%)</strong>"
            f"{_ref_html(res.holders_chart_ref)}</p>"
        )
    else:
        trend_html = f"<p><strong>30d Holder Count Trend:</strong> {_esc(NOT_AVAILABLE)}</p>"

    if res.top_holders:
        h_rows = []
        for h in res.top_holders[:10]:
            safe_h_url = _safe_http_url(h.solscan_url)
            addr_html = (
                f'<a href="{_esc(safe_h_url)}" target="_blank" rel="noopener">{_esc(_short_addr(h.address))}</a>'
                if safe_h_url
                else _esc(_short_addr(h.address))
            )
            h_rows.append(
                "<tr>"
                f"<td>{h.rank}</td>"
                f'<td class="mono">{addr_html}</td>'
                f"<td>{_esc(h.label or '-')}</td>"
                f"<td>{_esc(format_pct(h.percentage))}</td>"
                f"<td>{_esc(format_usd(h.value_usd))}</td>"
                f"<td>{_ref_html(h.source_ref) or '-'}</td>"
                "</tr>"
            )
        top_holders_html = (
            '<div class="table-wrap"><table>'
            "<thead><tr><th>Rank</th><th>Address</th><th>Label</th><th>Share %</th><th>Value USD</th><th>Source</th></tr></thead>"
            f"<tbody>{''.join(h_rows)}</tbody></table></div>"
        )
    else:
        top_holders_html = f'<div class="empty-box">{_esc(NOT_AVAILABLE)}</div>'

    # Cross-check & Security
    cc = res.cross_check
    cc_refs = ", ".join(r for r in [cc.cg_ref, cc.rpc_ref] if r)
    rpc_context_html = (
        f"<p><strong>Solana RPC Mint State:</strong> owner <code>{_esc(res.rpc_info.owner)}</code>, "
        f"decimals <code>{_esc(res.rpc_info.decimals)}</code>, "
        f"supply <code>{_esc(res.rpc_info.token_supply_ui or res.rpc_info.supply_raw)}</code>, "
        f"slot <code>{_esc(res.rpc_info.slot)}</code>{_ref_html(', '.join(res.rpc_info.source_refs or []))}</p>"
        if res.rpc_info and res.rpc_info.available
        else f"<p><strong>Solana RPC Mint State:</strong> RPC unavailable ({_esc(res.rpc_info.error if res.rpc_info else 'unavailable')})</p>"
    )

    social_links: list[str] = []
    for url in res.socials.get("websites") or []:
        safe = _safe_http_url(url)
        if safe:
            social_links.append(f'<a href="{_esc(safe)}" target="_blank" rel="noopener">Website</a>')
    for tw in res.socials.get("twitter") or []:
        handle = tw.lstrip("@").strip()
        if handle:
            social_links.append(
                f'<a href="https://x.com/{_esc(handle)}" target="_blank" rel="noopener">X (@{_esc(handle)})</a>'
            )
    for tg in res.socials.get("telegram") or []:
        handle = tg.lstrip("@").strip()
        if handle:
            social_links.append(
                f'<a href="https://t.me/{_esc(handle)}" target="_blank" rel="noopener">Telegram</a>'
            )
    for dc in res.socials.get("discord") or []:
        safe = _safe_http_url(dc)
        if safe:
            social_links.append(f'<a href="{_esc(safe)}" target="_blank" rel="noopener">Discord</a>')
    socials_html = " · ".join(social_links) if social_links else _esc(NOT_AVAILABLE)

    # Comparables
    if res.comparables:
        comp_rows = []
        for peer in res.comparables:
            rk = f"#{peer.market_cap_rank}" if peer.market_cap_rank is not None else NOT_AVAILABLE
            p_cls = ""
            if peer.price_change_24h_pct is not None:
                p_cls = "pos" if peer.price_change_24h_pct >= 0 else "neg"
            comp_rows.append(
                "<tr>"
                f"<td><strong>{_esc(peer.symbol)}</strong></td>"
                f"<td>{_esc(peer.name)}</td>"
                f"<td>{_esc(rk)}</td>"
                f"<td>{_esc(format_price(peer.price_usd))}</td>"
                f"<td>{_esc(format_usd(peer.market_cap_usd))}</td>"
                f'<td class="{p_cls}">{_esc(format_pct(peer.price_change_24h_pct, signed=True))}</td>'
                f"<td>{_ref_html(peer.source_ref) or '-'}</td>"
                "</tr>"
            )
        cat_lbl = res.category_name or res.category_id or "Category"
        rung_suffix = f" (priority rung {res.category_rung})" if res.category_rung is not None else ""
        comparables_html = (
            f"<p>Category chosen: <strong>{_esc(cat_lbl)}</strong>{_esc(rung_suffix)}{_ref_html(res.comparables_ref)}</p>"
            '<div class="table-wrap"><table>'
            "<thead><tr><th>Symbol</th><th>Name</th><th>Rank</th><th>Price USD</th><th>Market Cap</th><th>24h Change</th><th>Source</th></tr></thead>"
            f"<tbody>{''.join(comp_rows)}</tbody></table></div>"
        )
    else:
        comparables_html = f'<div class="empty-box">{_esc(res.comparables_note or NOT_AVAILABLE)}</div>'

    change_items = "".join(f"<li>{_esc(item)}</li>" for item in res.what_would_change)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(res.name)} ({_esc(res.symbol)}) — Solana Token Diligence</title>
<style>{_BASE_CSS}</style>
</head>
<body>
<div class="container">
  {nav_html}
  {fixture_banner}
  {warnings_banner}
  <header class="header-card">
    <div class="token-id">
      {img_html}
      <div class="token-title">
        <h1>{_esc(res.name)} <span class="muted">({_esc(res.symbol)})</span></h1>
        <div class="token-sub">
          Mint: {f'<a class="mono" href="{_esc(_safe_http_url(res.solscan_token_url))}" target="_blank" rel="noopener">{_esc(res.mint)}</a>' if _safe_http_url(res.solscan_token_url) else f'<span class="mono">{_esc(res.mint)}</span>'}
          · CoinGecko ID: <code>{_esc(res.coin_id or NOT_AVAILABLE)}</code>
          · Resolved: <code>{_esc(res.resolution_method)}</code>{_ref_html(res.resolution_ref)}
          · Fetched: <code>{_esc(res.fetched_at)}</code>
        </div>
      </div>
    </div>
    <div class="price-block">
      <div class="price-main">{_esc(res.price_usd.display)}{_ref_html(res.price_usd.source_ref)}</div>
      <div class="{chg_cls}">24h: {_esc(res.price_change_24h_pct.display)}{_ref_html(res.price_change_24h_pct.source_ref)}</div>
    </div>
  </header>

  {_attribution_top_html()}

  <section class="verdict-banner {band_cls}">
    <div>
      <div style="font-size:0.85rem;text-transform:uppercase;letter-spacing:0.05em;font-weight:700;">Composite Risk Verdict</div>
      <div class="verdict-score">{_esc(res.verdict_band)}</div>
      <div style="font-size:0.85rem;">based on {res.scored_pillars}/{res.total_pillars} pillars</div>
    </div>
    <div style="text-align:right;">
      <div style="font-size:0.85rem;">Score (0-100, 100 = lowest risk)</div>
      <div class="verdict-score">{_esc(comp_display)}</div>
    </div>
  </section>

  <section class="kpi-grid">
    <div class="kpi-card"><div class="kpi-label">Market Cap</div><div class="kpi-val">{_esc(res.market_cap_usd.display)}{_ref_html(res.market_cap_usd.source_ref)}</div></div>
    <div class="kpi-card"><div class="kpi-label">FDV</div><div class="kpi-val">{_esc(res.fdv_usd.display)}{_ref_html(res.fdv_usd.source_ref)}</div></div>
    <div class="kpi-card"><div class="kpi-label">24h Volume</div><div class="kpi-val">{_esc(res.volume_24h_usd.display)}{_ref_html(res.volume_24h_usd.source_ref)}</div></div>
    <div class="kpi-card"><div class="kpi-label">DEX Reserve</div><div class="kpi-val">{_esc(res.total_reserve_usd.display)}{_ref_html(res.total_reserve_usd.source_ref)}</div></div>
    <div class="kpi-card"><div class="kpi-label">Total Supply</div><div class="kpi-val">{_esc(res.total_supply_ui.display)}{_ref_html(res.total_supply_ui.source_ref)}</div></div>
    <div class="kpi-card"><div class="kpi-label">Market Cap Rank</div><div class="kpi-val">{_esc(res.market_cap_rank.display)}{_ref_html(res.market_cap_rank.source_ref)}</div></div>
  </section>

  <section class="subscore-grid">
    {''.join(_render_subscore_card_html(s) for s in res.subscores)}
  </section>

  <section class="card">
    <h2>Price History &amp; Realized Volatility</h2>
    <p class="muted">
      Interval: <code>{_esc(res.ohlcv_interval or NOT_AVAILABLE)}</code>
      · Annualized Volatility: <strong>{_esc(format_pct(res.annualized_vol_pct))}</strong>{_ref_html(res.ohlcv_ref if res.annualized_vol_pct is not None else '')}
      · Max Drawdown: <strong>{_esc(format_pct(res.max_drawdown_pct))}</strong>{_ref_html(res.ohlcv_ref if res.max_drawdown_pct is not None else '')}
      · Window Return: <strong>{_esc(format_pct(res.period_change_pct, signed=True))}</strong>{_ref_html(res.ohlcv_ref if res.period_change_pct is not None else '')}
    </p>
    {_render_price_svg(res.ohlcv_points)}
  </section>

  <section class="card">
    <h2>Liquidity Pools</h2>
    <p class="muted">
      Total Reserve: <strong>{_esc(res.total_reserve_usd.display)}</strong>{_ref_html(res.total_reserve_usd.source_ref)}
      · Reserve / MCap: <strong>{_esc(format_pct(res.reserve_to_mcap_pct))}</strong>
      · Top-Pool Share: <strong>{_esc(format_pct(res.top_pool_share_pct))}</strong>
    </p>
    {pools_html}
  </section>

  <section class="card">
    <h2>Holders &amp; Concentration</h2>
    <p><strong>Total Holders:</strong> {_esc(format_number(res.holder_count))}{_ref_html(res.holder_count_ref)}</p>
    {trend_html}
    {_render_holder_bars_html(res.distribution, res.distribution_ref)}
    {top_holders_html}
  </section>

  <section class="card">
    <h2>Security &amp; Solana JSON-RPC Cross-Check</h2>
    <div class="table-wrap" style="margin-bottom:12px;">
      <table>
        <thead><tr><th>Check</th><th>CoinGecko Info</th><th>Solana RPC</th><th>Status</th><th>Sources</th></tr></thead>
        <tbody>
          <tr>
            <td>Mint Authority</td>
            <td>{_esc(cc.cg_mint_authority)}</td>
            <td>{_esc(cc.rpc_mint_authority)}</td>
            <td><span class="badge {_status_badge_class(cc.mint_status)}">{_esc(cc.mint_status)}</span></td>
            <td>{_ref_html(cc_refs) or '-'}</td>
          </tr>
          <tr>
            <td>Freeze Authority</td>
            <td>{_esc(cc.cg_freeze_authority)}</td>
            <td>{_esc(cc.rpc_freeze_authority)}</td>
            <td><span class="badge {_status_badge_class(cc.freeze_status)}">{_esc(cc.freeze_status)}</span></td>
            <td>{_ref_html(cc_refs) or '-'}</td>
          </tr>
        </tbody>
      </table>
    </div>
    <p>
      <strong>Honeypot:</strong> {_esc(res.is_honeypot or NOT_AVAILABLE)}{_ref_html(res.honeypot_ref)} ·
      <strong>gt_score:</strong> {_esc(f'{res.gt_score:.2f}/100' if res.gt_score is not None else NOT_AVAILABLE)}{_ref_html(res.gt_score_ref)} ·
      <strong>GT Verified:</strong> {_esc('Yes' if res.gt_verified else ('No' if res.gt_verified is False else NOT_AVAILABLE))} ·
      <strong>Dev Holding:</strong> {_esc(format_pct(res.developer_holding_pct))}{_ref_html(res.dev_holding_ref)}
    </p>
    {rpc_context_html}
    <p><strong>Project Links:</strong> {socials_html}</p>
  </section>

  <section class="card">
    <h2>Category Comparables</h2>
    {comparables_html}
  </section>

  <section class="card">
    <h2>What Would Change This Assessment</h2>
    <ul>{change_items}</ul>
  </section>

  {_render_source_appendix_html(res.source_log.entries)}
  {_footer_html()}
</div>
</body>
</html>"""


# ---------------------------------------------------------------------------
# Two-Token Compare Mode
# ---------------------------------------------------------------------------


def _remap_ref(ref: str, mapping: dict[str, str]) -> str:
    if not ref:
        return ""
    keys = [mapping.get(p.strip(), p.strip()) for p in ref.split(",") if p.strip()]
    return ", ".join(keys)


def _merge_source_logs(a: AnalysisResult, b: AnalysisResult) -> tuple[SourceLog, dict[str, str], dict[str, str]]:
    merged = SourceLog()
    map_a = merged.merge_from(a.source_log)
    map_b = merged.merge_from(b.source_log)
    return merged, map_a, map_b


def _compare_rows(
    a: AnalysisResult,
    b: AnalysisResult,
    map_a: dict[str, str],
    map_b: dict[str, str],
    for_html: bool = False,
) -> list[tuple[str, str, str]]:
    def fmt_sub(res: AnalysisResult, idx: int) -> str:
        s = res.subscores[idx]
        return f"{s.score:.1f}/100" if s.score is not None else "insufficient data"

    def cell(val: str, ref: str, m: dict[str, str]) -> str:
        remapped = _remap_ref(ref, m)
        if for_html:
            return f"{_esc(val)}{_ref_html(remapped)}"
        return f"{_md_escape(val)}{_ref_tag(remapped)}"

    def plain(val: str) -> str:
        return _esc(val) if for_html else _md_escape(val)

    a_comp = format_verdict(a)
    b_comp = format_verdict(b)
    safe_a_url = _safe_http_url(a.solscan_token_url)
    safe_b_url = _safe_http_url(b.solscan_token_url)
    a_mint = (
        f'<a class="mono" href="{_esc(safe_a_url)}" target="_blank" rel="noopener">{_esc(a.mint)}</a>'
        if (for_html and safe_a_url)
        else (_esc(a.mint) if for_html else _md_link(_md_code(a.mint), a.solscan_token_url, escape_label=False))
    )
    b_mint = (
        f'<a class="mono" href="{_esc(safe_b_url)}" target="_blank" rel="noopener">{_esc(b.mint)}</a>'
        if (for_html and safe_b_url)
        else (_esc(b.mint) if for_html else _md_link(_md_code(b.mint), b.solscan_token_url, escape_label=False))
    )

    return [
        ("Mint Address", a_mint, b_mint),
        ("CoinGecko Rank", cell(a.market_cap_rank.display, a.market_cap_rank.source_ref, map_a), cell(b.market_cap_rank.display, b.market_cap_rank.source_ref, map_b)),
        ("Spot Price", cell(a.price_usd.display, a.price_usd.source_ref, map_a), cell(b.price_usd.display, b.price_usd.source_ref, map_b)),
        ("24h Change", cell(a.price_change_24h_pct.display, a.price_change_24h_pct.source_ref, map_a), cell(b.price_change_24h_pct.display, b.price_change_24h_pct.source_ref, map_b)),
        ("Market Cap", cell(a.market_cap_usd.display, a.market_cap_usd.source_ref, map_a), cell(b.market_cap_usd.display, b.market_cap_usd.source_ref, map_b)),
        ("FDV", cell(a.fdv_usd.display, a.fdv_usd.source_ref, map_a), cell(b.fdv_usd.display, b.fdv_usd.source_ref, map_b)),
        ("24h Volume", cell(a.volume_24h_usd.display, a.volume_24h_usd.source_ref, map_a), cell(b.volume_24h_usd.display, b.volume_24h_usd.source_ref, map_b)),
        ("DEX Pool Reserve", cell(a.total_reserve_usd.display, a.total_reserve_usd.source_ref, map_a), cell(b.total_reserve_usd.display, b.total_reserve_usd.source_ref, map_b)),
        ("Reserve / MCap", plain(format_pct(a.reserve_to_mcap_pct)), plain(format_pct(b.reserve_to_mcap_pct))),
        ("Top-Pool Share", plain(format_pct(a.top_pool_share_pct)), plain(format_pct(b.top_pool_share_pct))),
        ("Top-10 Holder Share", cell(format_pct(a.distribution.get("top_10")), a.distribution_ref, map_a), cell(format_pct(b.distribution.get("top_10")), b.distribution_ref, map_b)),
        ("Total Holders", cell(format_number(a.holder_count), a.holder_count_ref, map_a), cell(format_number(b.holder_count), b.holder_count_ref, map_b)),
        ("30d Holder Trend", cell(format_pct(a.holder_trend_pct, signed=True), a.holders_chart_ref if a.holder_trend_pct is not None else "", map_a), cell(format_pct(b.holder_trend_pct, signed=True), b.holders_chart_ref if b.holder_trend_pct is not None else "", map_b)),
        ("Annualized Volatility", cell(format_pct(a.annualized_vol_pct), a.ohlcv_ref if a.annualized_vol_pct is not None else "", map_a), cell(format_pct(b.annualized_vol_pct), b.ohlcv_ref if b.annualized_vol_pct is not None else "", map_b)),
        ("Max Drawdown", cell(format_pct(a.max_drawdown_pct), a.ohlcv_ref if a.max_drawdown_pct is not None else "", map_a), cell(format_pct(b.max_drawdown_pct), b.ohlcv_ref if b.ohlcv_ref and b.max_drawdown_pct is not None else "", map_b)),
        ("Mint Authority Cross-Check", plain(a.cross_check.mint_status), plain(b.cross_check.mint_status)),
        ("Freeze Authority Cross-Check", plain(a.cross_check.freeze_status), plain(b.cross_check.freeze_status)),
        ("GeckoTerminal gt_score", cell(f"{a.gt_score:.2f}/100" if a.gt_score is not None else NOT_AVAILABLE, a.gt_score_ref, map_a), cell(f"{b.gt_score:.2f}/100" if b.gt_score is not None else NOT_AVAILABLE, b.gt_score_ref, map_b)),
        ("Composite Score & Verdict", plain(a_comp), plain(b_comp)),
        ("Liquidity Sub-Score", plain(fmt_sub(a, 0)), plain(fmt_sub(b, 0))),
        ("Holder Concentration Sub-Score", plain(fmt_sub(a, 1)), plain(fmt_sub(b, 1))),
        ("Market Stability Sub-Score", plain(fmt_sub(a, 2)), plain(fmt_sub(b, 2))),
        ("Security Flags Sub-Score", plain(fmt_sub(a, 3)), plain(fmt_sub(b, 3))),
        ("Maturity & Presence Sub-Score", plain(fmt_sub(a, 4)), plain(fmt_sub(b, 4))),
    ]


def render_compare_markdown(a: AnalysisResult, b: AnalysisResult) -> str:
    """Render side-by-side two-token comparison in Markdown with unified Source Appendix."""
    merged, map_a, map_b = _merge_source_logs(a, b)
    rows = _compare_rows(a, b, map_a, map_b, for_html=False)
    lines: list[str] = []
    lines.append(f"# Token Diligence Comparison: {_md_escape(a.symbol)} vs {_md_escape(b.symbol)}")
    lines.append("")
    if a.is_fixture or b.is_fixture:
        lines.append("> **FIXTURE DATA**: At least one side uses synthetic offline fixture data.")
        lines.append("")
    for res in (a, b):
        for warning in res.warnings:
            lines.append(f"> **WARNING ({_md_escape(res.symbol)})**: {_md_escape(warning)}")
    if a.warnings or b.warnings:
        lines.append("")
    lines.append(
        "_Data provided by [CoinGecko](https://www.coingecko.com) · "
        "On-chain data provided by [GeckoTerminal](https://www.geckoterminal.com)_"
    )
    lines.append("")
    lines.append(f"| Dimension | {_md_escape(a.name)} ({_md_escape(a.symbol)}) | {_md_escape(b.name)} ({_md_escape(b.symbol)}) |")
    lines.append("|---|---|---|")
    for dim, val_a, val_b in rows:
        lines.append(f"| {_md_escape(dim)} | {val_a} | {val_b} |")
    lines.append("")
    lines.append("## Source appendix")
    lines.append("")
    lines.append("| Key | Source | Endpoint | HTTP Status | Fetched At (UTC) | Notes |")
    lines.append("|---|---|---|---|---|---|")
    for s in merged.entries:
        notes = s.note or ("cached" if s.cached else "live")
        lines.append(
            f"| {_md_escape(s.key)} | {_md_escape(s.source)} | {_md_code(s.endpoint)} | {_md_escape(s.status)} | {_md_code(s.fetched_at)} | {_md_escape(notes)} |"
        )
    lines.append("")
    lines.append("## Sources & attribution")
    lines.append("")
    lines.append("- [Data provided by CoinGecko](https://www.coingecko.com)")
    lines.append("- [On-chain data provided by GeckoTerminal](https://www.geckoterminal.com)")
    lines.append("- [Powered by CoinGecko API](https://www.coingecko.com/en/api/)")
    lines.append("")
    lines.append("_Research aid only, not financial advice._")
    lines.append("")
    return "\n".join(lines)


def render_compare_html(a: AnalysisResult, b: AnalysisResult, nav_html: str = "") -> str:
    """Render side-by-side two-token comparison in self-contained HTML."""
    merged, map_a, map_b = _merge_source_logs(a, b)
    rows = _compare_rows(a, b, map_a, map_b, for_html=True)
    row_html = "\n".join(
        f"<tr><td><strong>{_esc(dim)}</strong></td><td>{va}</td><td>{vb}</td></tr>"
        for dim, va, vb in rows
    )
    fixture_banner = (
        '<div class="fixture-banner">FIXTURE DATA — Synthetic offline bundle for demonstration and testing, not live quotes.</div>'
        if (a.is_fixture or b.is_fixture)
        else ""
    )
    warnings_banner = "".join(
        f'<div class="fixture-banner" style="background:#fff7ed;border-color:#fb923c;color:#9a3412;">{_esc(res.symbol)}: {_esc(w)}</div>'
        for res in (a, b)
        for w in res.warnings
    )
    safe_a_url = _safe_http_url(a.solscan_token_url)
    safe_b_url = _safe_http_url(b.solscan_token_url)
    link_a = (
        f'<a href="{_esc(safe_a_url)}" target="_blank" rel="noopener">{_esc(a.name)} ({_esc(a.symbol)})</a>'
        if safe_a_url
        else f"{_esc(a.name)} ({_esc(a.symbol)})"
    )
    link_b = (
        f'<a href="{_esc(safe_b_url)}" target="_blank" rel="noopener">{_esc(b.name)} ({_esc(b.symbol)})</a>'
        if safe_b_url
        else f"{_esc(b.name)} ({_esc(b.symbol)})"
    )
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(a.symbol)} vs {_esc(b.symbol)} — Solana Token Comparison</title>
<style>{_BASE_CSS}</style>
</head>
<body>
<div class="container">
  {nav_html}
  {fixture_banner}
  {warnings_banner}
  <header class="header-card">
    <div>
      <h1 style="margin:0;">Side-by-Side Comparison: {_esc(a.symbol)} vs {_esc(b.symbol)}</h1>
      <div class="token-sub">
        {link_a}
        vs
        {link_b}
      </div>
    </div>
  </header>
  {_attribution_top_html()}
  <section class="card">
    <h2>Comparison Matrix</h2>
    <div class="table-wrap">
      <table>
        <thead><tr><th>Dimension</th><th>{_esc(a.name)} ({_esc(a.symbol)})</th><th>{_esc(b.name)} ({_esc(b.symbol)})</th></tr></thead>
        <tbody>{row_html}</tbody>
      </table>
    </div>
  </section>
  {_render_source_appendix_html(merged.entries)}
  {_footer_html()}
</div>
</body>
</html>"""
