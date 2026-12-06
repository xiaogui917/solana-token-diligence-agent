"""Token data collection, Solana RPC cross-check, and deterministic risk scoring."""

from __future__ import annotations

import json
import math
import re
import statistics
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from diligence.client import ApiResult, CoinGeckoClient, SourceLog, utc_now_iso
from diligence.resolve import ResolvedToken, resolve_token
from diligence.solana_rpc import RpcMintInfo, SolanaRpcClient, parse_rpc_bundle_dict


NOT_AVAILABLE = "Not available from CoinGecko API"

# Broad/meta category names hard-excluded when picking category comparables.
# Note: "solana ecosystem" is handled separately as priority rung 3 (last resort).
_BROAD_CATEGORIES = {
    "cryptocurrency",
    "ecosystem",
    "made in usa",
    "ftx holdings",
    "alameda research portfolio",
    "multicoin capital portfolio",
}

_PRIMARY_FUNCTIONAL_CATS = (
    "decentralized exchange",
    "dex",
    "aggregator",
    "lending",
    "derivatives",
    "perpetual",
    "perpetuals",
    "liquid staking",
    "staking",
    "gaming",
    "artificial intelligence",
    "ai",
    "nft",
    "oracle",
    "depin",
    "launchpad",
    "yield",
    "stablecoin",
    "stablecoins",
    "real world assets",
    "rwa",
    "payments",
)


@dataclass
class MetricValue:
    """Single traced datum with display text and source appendix ref."""

    value: Any
    display: str
    source_ref: str = ""


@dataclass
class SubScoreInput:
    """Individual input line shown inside a sub-score breakdown."""

    label: str
    display: str
    source_ref: str = ""


@dataclass
class SubScore:
    """One of the five risk scoring pillars."""

    key: str
    title: str
    score: float | None
    status: str  # "scored" or "insufficient data"
    inputs: list[SubScoreInput]
    explanation: str


@dataclass
class PoolInfo:
    """Normalized liquidity pool record."""

    address: str
    name: str
    dex: str
    reserve_usd: float | None
    volume_24h_usd: float | None
    buys_24h: int | None
    sells_24h: int | None
    pool_created_at: str | None
    age_days: float | None
    solscan_url: str
    source_ref: str


@dataclass
class HolderRow:
    """Top-holder entry."""

    rank: int
    address: str
    label: str | None
    amount: float | None
    percentage: float | None
    value_usd: float | None
    solscan_url: str
    source_ref: str


@dataclass
class OhlcvPoint:
    """Single OHLCV candle ordered oldest-to-newest."""

    timestamp: int
    date_str: str
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass
class ComparablePeer:
    """Same-category peer token from /coins/markets."""

    coin_id: str
    symbol: str
    name: str
    price_usd: float | None
    market_cap_usd: float | None
    price_change_24h_pct: float | None
    market_cap_rank: int | None
    source_ref: str


@dataclass
class CrossCheckResult:
    """Comparison of CoinGecko authority flags vs Solana JSON-RPC mint data."""

    cg_mint_authority: str
    cg_freeze_authority: str
    rpc_mint_authority: str
    rpc_freeze_authority: str
    mint_status: str  # AGREE | DISAGREE | RPC unavailable | CoinGecko unavailable
    freeze_status: str
    cg_ref: str
    rpc_ref: str


@dataclass
class TokenBundle:
    """Raw API + RPC payloads gathered for one Solana token."""

    query: str
    mint: str
    coin_id: str | None = None
    resolution_method: str = ""
    resolution_refs: list[str] = field(default_factory=list)
    token_payload: dict[str, Any] | None = None
    token_ref: str = ""
    info_payload: dict[str, Any] | None = None
    info_ref: str = ""
    top_holders_payload: dict[str, Any] | None = None
    top_holders_ref: str = ""
    holders_chart_payload: dict[str, Any] | None = None
    holders_chart_ref: str = ""
    ohlcv_payload: dict[str, Any] | None = None
    ohlcv_ref: str = ""
    ohlcv_interval: str | None = None
    pools_payload: dict[str, Any] | None = None
    pools_ref: str = ""
    coin_payload: dict[str, Any] | None = None
    coin_ref: str = ""
    simple_price_payload: dict[str, Any] | None = None
    simple_price_ref: str = ""
    comparables_payload: list[dict[str, Any]] | None = None
    comparables_ref: str = ""
    comparables_category_name: str | None = None
    comparables_category_id: str | None = None
    comparables_category_rung: int | None = None
    comparables_note: str | None = None
    rpc_info: RpcMintInfo | None = None
    is_fixture: bool = False
    reference_time: str | None = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class AnalysisResult:
    """Complete structured diligence memo model."""

    query: str
    mint: str
    coin_id: str | None
    name: str
    symbol: str
    image_url: str | None
    decimals: int | None
    solscan_token_url: str
    fetched_at: str
    is_fixture: bool
    resolution_method: str
    resolution_ref: str

    # Headline market metrics
    price_usd: MetricValue
    price_change_24h_pct: MetricValue
    market_cap_usd: MetricValue
    fdv_usd: MetricValue
    volume_24h_usd: MetricValue
    total_reserve_usd: MetricValue
    total_supply_ui: MetricValue
    market_cap_rank: MetricValue

    # Scoring
    composite_score: float | None
    verdict_band: str
    subscores: list[SubScore]

    # Price & volatility
    ohlcv_interval: str | None
    ohlcv_points: list[OhlcvPoint]
    ohlcv_ref: str
    daily_vol_pct: float | None
    annualized_vol_pct: float | None
    max_drawdown_pct: float | None
    period_change_pct: float | None
    turnover_24h_pct: float | None

    # Liquidity pools
    pools: list[PoolInfo]
    reserve_to_mcap_pct: float | None
    top_pool_share_pct: float | None
    pools_ref: str

    # Holders
    holder_count: int | None
    holder_count_ref: str
    distribution: dict[str, float | None]
    distribution_ref: str
    top_holders: list[HolderRow]
    top_holders_ref: str
    holders_chart: list[tuple[str, int]]
    holders_chart_ref: str
    holder_trend_delta: int | None
    holder_trend_pct: float | None

    # Security & RPC
    cross_check: CrossCheckResult
    rpc_info: RpcMintInfo | None
    is_honeypot: str | None
    honeypot_ref: str
    gt_score: float | None
    gt_score_ref: str
    gt_verified: bool | None
    developer_holding_pct: float | None
    dev_holding_ref: str
    socials: dict[str, list[str]]
    info_ref: str

    # Comparables
    category_name: str | None
    category_id: str | None
    comparables: list[ComparablePeer]
    comparables_note: str | None
    comparables_ref: str

    # Narrative & traceability
    what_would_change: list[str]
    source_log: SourceLog
    scored_pillars: int = 0
    total_pillars: int = 5
    category_rung: int | None = None
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _as_dict(value: Any) -> dict[str, Any]:
    """Return value when it is a dict, otherwise an empty dict."""
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    """Return value as a list when it is a list/tuple, otherwise an empty list."""
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return []


def _data_attrs(payload: Any) -> dict[str, Any]:
    """Safely extract payload['data']['attributes'] as a dict."""
    return _as_dict(_as_dict(_as_dict(payload).get("data")).get("attributes"))


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
    except (ValueError, TypeError):
        return None
    if not math.isfinite(num):
        return None
    return num


def _to_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        if isinstance(val, str):
            val = val.strip()
            if not val:
                return None
            return int(float(val))
        return int(val)
    except (ValueError, TypeError):
        return None


def _parse_iso_dt(ts: str | None) -> datetime | None:
    if not ts or not isinstance(ts, str):
        return None
    cleaned = ts.strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _clamp(val: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, val))


def _piecewise_score(value: float, anchors: list[tuple[float, float]]) -> float:
    """Linearly interpolate value against sorted (x, score) anchor pairs."""
    if value <= anchors[0][0]:
        return float(anchors[0][1])
    if value >= anchors[-1][0]:
        return float(anchors[-1][1])
    for i in range(len(anchors) - 1):
        x0, y0 = anchors[i]
        x1, y1 = anchors[i + 1]
        if x0 <= value <= x1:
            if x1 == x0:
                return float(y1)
            ratio = (value - x0) / (x1 - x0)
            return float(y0 + ratio * (y1 - y0))
    return float(anchors[-1][1])


def _weighted_average(parts: list[tuple[float, float]]) -> float | None:
    if not parts:
        return None
    total_w = sum(w for _, w in parts)
    if total_w <= 0:
        return None
    return round(sum(score * w for score, w in parts) / total_w, 1)


def _join_refs(*refs: str) -> str:
    """Merge comma-separated S# references preserving order without duplicates."""
    seen: list[str] = []
    for ref in refs:
        if not ref:
            continue
        for token in ref.split(","):
            k = token.strip()
            if k and k not in seen:
                seen.append(k)
    return ", ".join(seen)


def format_usd(value: float | None) -> str:
    """Format a USD price or dollar figure cleanly across micro-cap decimals."""
    if value is None:
        return NOT_AVAILABLE
    abs_v = abs(value)
    if abs_v == 0:
        return "$0.00"
    if abs_v >= 1_000_000_000:
        return f"${value / 1_000_000_000:,.2f}B"
    if abs_v >= 1_000_000:
        return f"${value / 1_000_000:,.2f}M"
    if abs_v >= 1_000:
        return f"${value:,.2f}"
    if abs_v >= 1.0:
        return f"${value:,.4f}"
    if abs_v >= 0.001:
        return f"${value:,.6f}"
    return f"${value:.8f}".rstrip("0").rstrip(".")


def format_price(value: float | None) -> str:
    """Format token spot price preserving precision for small meme tokens."""
    if value is None:
        return NOT_AVAILABLE
    abs_v = abs(value)
    if abs_v == 0:
        return "$0.00"
    if abs_v >= 1000:
        return f"${value:,.2f}"
    if abs_v >= 1:
        return f"${value:,.4f}"
    if abs_v >= 0.01:
        return f"${value:,.6f}"
    return f"${value:.10f}".rstrip("0").rstrip(".")


def format_pct(value: float | None, signed: bool = False) -> str:
    """Format percentage value or Not available."""
    if value is None:
        return NOT_AVAILABLE
    if signed:
        return f"{value:+.2f}%"
    return f"{value:.2f}%"


def format_number(value: float | int | None) -> str:
    """Format large integer/float supply or counts."""
    if value is None:
        return NOT_AVAILABLE
    if isinstance(value, int):
        return f"{value:,}"
    if abs(value) >= 1_000_000_000:
        return f"{value / 1_000_000_000:,.2f}B"
    if abs(value) >= 1_000_000:
        return f"{value / 1_000_000:,.2f}M"
    return f"{value:,.2f}"


def verdict_band_for_score(
    score: float | None, available_pillars: int | None = None
) -> str:
    """Map composite score (0-100) to deterministic verdict band."""
    if score is None or (available_pillars is not None and available_pillars < 3):
        return "Insufficient data"
    if score >= 75.0:
        return "Lower risk"
    if score >= 55.0:
        return "Moderate"
    if score >= 35.0:
        return "Elevated"
    return "High"


def format_verdict_summary(
    verdict_band: str,
    composite_score: float | None,
    scored_pillars: int,
    total_pillars: int = 5,
) -> str:
    """Format verdict with pillar coverage qualifier."""
    if scored_pillars >= 3 and composite_score is not None:
        return (
            f"{verdict_band} ({composite_score:.1f}/100, "
            f"based on {scored_pillars}/{total_pillars} pillars)"
        )
    return f"Insufficient data (based on {scored_pillars}/{total_pillars} pillars)"


def format_verdict(res: AnalysisResult) -> str:
    """Format AnalysisResult verdict with pillar coverage qualifier."""
    return format_verdict_summary(
        res.verdict_band,
        res.composite_score,
        res.scored_pillars,
        res.total_pillars,
    )


# ---------------------------------------------------------------------------
# Live Fetching & Fixture Loading
# ---------------------------------------------------------------------------


def _norm_cat(text: str) -> str:
    """Normalize category name/id: casefold and treat hyphens/spaces equivalently."""
    return re.sub(r"\s+", " ", text.strip().replace("-", " ")).casefold()


def _is_solana_ecosystem(norm_name: str, norm_id: str) -> bool:
    return norm_name == "solana ecosystem" or norm_id == "solana ecosystem"


def _is_hard_excluded_category(norm_name: str, norm_id: str) -> bool:
    if _is_solana_ecosystem(norm_name, norm_id):
        return False
    for text in (norm_name, norm_id):
        if not text:
            continue
        if text in _BROAD_CATEGORIES:
            return True
        if "ecosystem" in text:
            return True
        if re.search(r"\bchain\b", text):
            return True
        if re.search(r"\blayer\b", text):
            return True
        if re.search(r"\bbridg(?:e|ed)\b", text):
            return True
        if re.search(r"\bwrapped\b", text):
            return True
        if re.search(r"\bindex\b", text):
            return True
        if re.search(r"\bmade in\b", text):
            return True
        if re.search(r"\b(?:portfolio|holdings)\b", text):
            return True
    return False


def _category_priority(norm_name: str, norm_id: str) -> tuple[int, int] | None:
    """Return (rung, sub_rank) for a category or None if hard-excluded.

    Priority ladder:
    - Rung 1: solana+meme > meme > solana+topic
    - Rung 2: functional topical categories (dex, defi, gaming, ...) > other non-excluded
    - Rung 3: Solana Ecosystem (last resort)
    """
    if _is_solana_ecosystem(norm_name, norm_id):
        return (3, 0)
    if _is_hard_excluded_category(norm_name, norm_id):
        return None

    combined = f"{norm_name} {norm_id}".strip()
    has_solana = bool(re.search(r"\bsolana\b", combined))
    has_meme = "meme" in combined
    if has_solana and has_meme:
        return (1, 0)
    if has_meme:
        return (1, 1)
    if has_solana:
        return (1, 2)

    for kw in _PRIMARY_FUNCTIONAL_CATS:
        if re.search(rf"\b{re.escape(kw)}\b", combined):
            return (2, 0)
    if re.search(r"\b(?:defi|decentralized finance)\b", combined):
        return (2, 1)
    return (2, 2)


def _select_category_candidates(
    coin_categories: list[Any],
    cat_list: list[Any],
) -> list[tuple[str, str, int]]:
    """Return prioritized [(category_id, matched_name, rung), ...] for coin_categories."""
    if not coin_categories or not cat_list:
        return []

    by_name: dict[str, tuple[str, str]] = {}
    by_id: dict[str, tuple[str, str]] = {}
    for item in cat_list:
        if not isinstance(item, dict):
            continue
        raw_cid = item.get("category_id") or item.get("id")
        raw_cname = item.get("name")
        cid = str(raw_cid).strip() if raw_cid else ""
        cname = str(raw_cname).strip() if raw_cname else cid
        if not cid:
            continue
        if raw_cname:
            by_name.setdefault(_norm_cat(cname), (cid, cname))
        by_id.setdefault(_norm_cat(cid), (cid, cname))

    best_by_cid: dict[str, tuple[tuple[int, int, int], str, str, int]] = {}
    for idx, raw_name in enumerate(coin_categories):
        if not isinstance(raw_name, str) or not raw_name.strip():
            continue
        key = _norm_cat(raw_name)
        matched = by_name.get(key) or by_id.get(key)
        if not matched:
            continue
        cid, cname = matched
        prio = _category_priority(_norm_cat(cname), _norm_cat(cid))
        if prio is None:
            continue
        rung, sub_rank = prio
        sort_key = (rung, sub_rank, idx)
        prev = best_by_cid.get(cid)
        if prev is None or sort_key < prev[0]:
            best_by_cid[cid] = (sort_key, cid, cname, rung)

    ranked = sorted(best_by_cid.values(), key=lambda rec: rec[0])
    return [(cid, cname, rung) for _, cid, cname, rung in ranked]


def _select_category_id(
    coin_categories: list[str],
    cat_list: list[dict[str, Any]],
) -> tuple[str | None, str | None]:
    """Map coin.categories display names/ids -> highest-priority (category_id, matched_name)."""
    candidates = _select_category_candidates(coin_categories, cat_list)
    if not candidates:
        return None, None
    return candidates[0][0], candidates[0][1]


def _warn_if_failed(res: ApiResult, label: str) -> None:
    """Record a clear warning in SourceLog note when an optional API call fails."""
    if res.ok:
        return
    detail = res.source_entry.note or res.error or f"HTTP {res.status}"
    if not detail.startswith("Warning:"):
        res.source_entry.note = f"Warning: {label} unavailable ({detail})"


def fetch_token_bundle(
    query: str,
    client: CoinGeckoClient,
    rpc_client: SolanaRpcClient | None = None,
) -> tuple[TokenBundle, SourceLog]:
    """Resolve token and fetch all CoinGecko + Solana RPC datasets gracefully."""
    log = SourceLog()
    resolved: ResolvedToken = resolve_token(query, client, source_log=log)
    mint = resolved.mint

    bundle = TokenBundle(
        query=query.strip(),
        mint=mint,
        coin_id=resolved.coin_id,
        resolution_method=resolved.resolution_method,
        resolution_refs=list(resolved.source_refs),
        coin_payload=resolved.coin_payload,
        token_payload=resolved.token_payload,
        warnings=list(resolved.warnings),
    )
    if resolved.coin_payload and resolved.source_refs:
        bundle.coin_ref = resolved.source_refs[-1]
    if resolved.token_payload and resolved.source_refs:
        bundle.token_ref = resolved.source_refs[0]

    # 1. Core on-chain token overview (+ top_pools); auth failure must abort cleanly.
    if bundle.token_payload is None:
        tok_res = client.get(
            f"/onchain/networks/solana/tokens/{mint}",
            params={"include": "top_pools"},
            source_log=log,
            raise_on_auth=True,
        )
        bundle.token_ref = tok_res.source_entry.key
        if tok_res.ok and isinstance(tok_res.data, dict):
            bundle.token_payload = tok_res.data
        else:
            _warn_if_failed(tok_res, "core token overview")

    # Discover coin_id from on-chain attributes if not resolved yet
    if bundle.token_payload:
        attrs = _data_attrs(bundle.token_payload)
        onchain_coin_id = attrs.get("coingecko_coin_id")
        if onchain_coin_id and not bundle.coin_id:
            bundle.coin_id = str(onchain_coin_id)

    # 2. /coins/{id} if we have coin_id and haven't fetched coin_payload yet
    if bundle.coin_id and bundle.coin_payload is None:
        coin_res = client.get(
            f"/coins/{bundle.coin_id}",
            params={
                "localization": "false",
                "tickers": "false",
                "market_data": "true",
                "community_data": "false",
                "developer_data": "false",
            },
            source_log=log,
        )
        bundle.coin_ref = coin_res.source_entry.key
        if coin_res.ok and isinstance(coin_res.data, dict):
            bundle.coin_payload = coin_res.data
        else:
            _warn_if_failed(coin_res, "CoinGecko coin metadata")

    # 3. /onchain/networks/solana/tokens/{mint}/info
    info_res = client.get(f"/onchain/networks/solana/tokens/{mint}/info", source_log=log)
    bundle.info_ref = info_res.source_entry.key
    if info_res.ok and isinstance(info_res.data, dict):
        bundle.info_payload = info_res.data
    else:
        _warn_if_failed(info_res, "token security/holder info")

    # 4. /top_holders
    holders_res = client.get(
        f"/onchain/networks/solana/tokens/{mint}/top_holders", source_log=log
    )
    bundle.top_holders_ref = holders_res.source_entry.key
    if holders_res.ok and isinstance(holders_res.data, dict):
        bundle.top_holders_payload = holders_res.data
    else:
        _warn_if_failed(holders_res, "top holders")

    # 5. /holders_chart?days=30
    chart_res = client.get(
        f"/onchain/networks/solana/tokens/{mint}/holders_chart",
        params={"days": 30},
        source_log=log,
    )
    bundle.holders_chart_ref = chart_res.source_entry.key
    if chart_res.ok and isinstance(chart_res.data, dict):
        bundle.holders_chart_payload = chart_res.data
    else:
        _warn_if_failed(chart_res, "30d holders chart")

    # 6. /ohlcv/day?limit=30 (fallback to /ohlcv/hour?aggregate=4&limit=42 if insufficient)
    ohlcv_res = client.get(
        f"/onchain/networks/solana/tokens/{mint}/ohlcv/day",
        params={"limit": 30},
        source_log=log,
    )
    bundle.ohlcv_ref = ohlcv_res.source_entry.key
    if ohlcv_res.ok and isinstance(ohlcv_res.data, dict):
        rows = _as_list(_data_attrs(ohlcv_res.data).get("ohlcv_list"))
        if len(rows) >= 5:
            bundle.ohlcv_payload = ohlcv_res.data
            bundle.ohlcv_interval = "1d"
        else:
            hour_res = client.get(
                f"/onchain/networks/solana/tokens/{mint}/ohlcv/hour",
                params={"aggregate": 4, "limit": 42},
                source_log=log,
            )
            if hour_res.ok and isinstance(hour_res.data, dict):
                hour_rows = _as_list(_data_attrs(hour_res.data).get("ohlcv_list"))
                if len(hour_rows) >= len(rows):
                    bundle.ohlcv_payload = hour_res.data
                    bundle.ohlcv_ref = hour_res.source_entry.key
                    bundle.ohlcv_interval = "4h"
                elif rows:
                    bundle.ohlcv_payload = ohlcv_res.data
                    bundle.ohlcv_interval = "1d"
            else:
                _warn_if_failed(hour_res, "4h OHLCV fallback")
                if rows:
                    bundle.ohlcv_payload = ohlcv_res.data
                    bundle.ohlcv_interval = "1d"
    else:
        _warn_if_failed(ohlcv_res, "daily OHLCV")
        hour_res = client.get(
            f"/onchain/networks/solana/tokens/{mint}/ohlcv/hour",
            params={"aggregate": 4, "limit": 42},
            source_log=log,
        )
        if hour_res.ok and isinstance(hour_res.data, dict):
            bundle.ohlcv_payload = hour_res.data
            bundle.ohlcv_ref = hour_res.source_entry.key
            bundle.ohlcv_interval = "4h"
        else:
            _warn_if_failed(hour_res, "4h OHLCV")

    # 7. /pools?page=1
    pools_res = client.get(
        f"/onchain/networks/solana/tokens/{mint}/pools",
        params={"page": 1},
        source_log=log,
    )
    bundle.pools_ref = pools_res.source_entry.key
    if pools_res.ok and isinstance(pools_res.data, dict):
        bundle.pools_payload = pools_res.data
    else:
        _warn_if_failed(pools_res, "DEX pools directory")

    # 8. Simple token price fallback if main token payload lacks spot price
    tok_attrs = _data_attrs(bundle.token_payload)
    if _to_float(tok_attrs.get("price_usd")) is None:
        sp_res = client.get(
            f"/onchain/simple/networks/solana/token_price/{mint}",
            params={"include_24hr_price_change": "true"},
            source_log=log,
        )
        bundle.simple_price_ref = sp_res.source_entry.key
        if sp_res.ok and isinstance(sp_res.data, dict):
            bundle.simple_price_payload = sp_res.data
        else:
            _warn_if_failed(sp_res, "simple spot price")

    # 9. Category comparables (priority ladder with self-exclusion fallback)
    coin_cats = _as_list(_as_dict(bundle.coin_payload).get("categories"))
    if coin_cats:
        cat_list_res = client.get("/coins/categories/list", source_log=log)
        cat_rows = (
            cat_list_res.data
            if cat_list_res.ok and isinstance(cat_list_res.data, list)
            else None
        )
        if cat_rows is None:
            _warn_if_failed(cat_list_res, "categories list")
            cat_full_res = client.get("/coins/categories", source_log=log)
            if cat_full_res.ok and isinstance(cat_full_res.data, list):
                cat_rows = cat_full_res.data
            else:
                _warn_if_failed(cat_full_res, "categories directory")

        if cat_rows:
            candidates = _select_category_candidates(coin_cats, cat_rows)
            if candidates:
                self_coin_id = (
                    bundle.coin_id or _as_dict(bundle.coin_payload).get("id") or ""
                )
                self_cid_cf = str(self_coin_id).strip().casefold()
                last_err_status: int | str | None = None
                for cat_id, cat_name, rung in candidates:
                    mkt_res = client.get(
                        "/coins/markets",
                        params={
                            "vs_currency": "usd",
                            "category": cat_id,
                            "order": "market_cap_desc",
                            "per_page": 10,
                            "page": 1,
                        },
                        source_log=log,
                    )
                    if not mkt_res.ok or not isinstance(mkt_res.data, list):
                        last_err_status = mkt_res.status
                        _warn_if_failed(mkt_res, f"category peers ({cat_id})")
                        continue
                    peers_non_self = [
                        row
                        for row in mkt_res.data
                        if isinstance(row, dict)
                        and (
                            not self_cid_cf
                            or str(row.get("id") or "").strip().casefold() != self_cid_cf
                        )
                    ]
                    if not peers_non_self:
                        mkt_res.source_entry.note = (
                            f"0 non-self peers in {cat_name}; trying next priority rung"
                        )
                        continue
                    bundle.comparables_category_id = cat_id
                    bundle.comparables_category_name = cat_name
                    bundle.comparables_category_rung = rung
                    bundle.comparables_payload = mkt_res.data
                    bundle.comparables_ref = mkt_res.source_entry.key
                    break

                if bundle.comparables_payload is None:
                    if last_err_status is not None:
                        bundle.comparables_note = (
                            f"{NOT_AVAILABLE} (category peers endpoint returned {last_err_status})"
                        )
                    else:
                        bundle.comparables_note = (
                            f"{NOT_AVAILABLE} (matching categories returned zero non-self peers)"
                        )
            else:
                bundle.comparables_note = (
                    f"{NOT_AVAILABLE} (no eligible CoinGecko peer category after excluding ecosystem/chain/index labels)"
                )
        else:
            bundle.comparables_note = (
                f"{NOT_AVAILABLE} (failed to fetch CoinGecko categories list)"
            )
    else:
        bundle.comparables_note = (
            f"{NOT_AVAILABLE} (token has no mapped CoinGecko coin categories)"
        )

    # 10. Solana JSON-RPC cross-check
    rpc = rpc_client or SolanaRpcClient()
    bundle.rpc_info = rpc.inspect_mint(mint, source_log=log)

    return bundle, log


def load_bundle_from_fixture(fixture_path: str | Path) -> tuple[TokenBundle, SourceLog]:
    """Load an offline fixture JSON bundle into (TokenBundle, SourceLog)."""
    raw = _as_dict(json.loads(Path(fixture_path).read_text(encoding="utf-8")))
    log = SourceLog()
    key_map: dict[str, str] = {}
    for entry in _as_list(raw.get("source_log")):
        if not isinstance(entry, dict):
            continue
        recorded = log.record(
            source=entry.get("source", "CoinGecko"),
            endpoint=entry.get("endpoint", ""),
            status=entry.get("status", 200),
            fetched_at=entry.get("fetched_at"),
            cached=bool(entry.get("cached", False)),
            note=entry.get("note", "fixture data"),
        )
        if entry.get("key"):
            key_map[str(entry["key"])] = recorded.key

    def remap(old_key: str | None) -> str:
        if not old_key:
            return ""
        return key_map.get(old_key, old_key)

    refs = _as_dict(raw.get("refs"))
    mint = str(raw["mint"])
    rpc_raw = raw.get("rpc")
    rpc_info = parse_rpc_bundle_dict(mint, rpc_raw)
    if rpc_info.source_refs:
        rpc_info.source_refs = [remap(r) for r in rpc_info.source_refs]

    bundle = TokenBundle(
        query=raw.get("query", mint),
        mint=mint,
        coin_id=raw.get("coin_id"),
        resolution_method=raw.get("resolution_method", "fixture"),
        resolution_refs=[remap(r) for r in _as_list(refs.get("resolution"))],
        token_payload=raw.get("token"),
        token_ref=remap(refs.get("token")),
        info_payload=raw.get("info"),
        info_ref=remap(refs.get("info")),
        top_holders_payload=raw.get("top_holders"),
        top_holders_ref=remap(refs.get("top_holders")),
        holders_chart_payload=raw.get("holders_chart"),
        holders_chart_ref=remap(refs.get("holders_chart")),
        ohlcv_payload=raw.get("ohlcv"),
        ohlcv_ref=remap(refs.get("ohlcv")),
        ohlcv_interval=raw.get("ohlcv_interval"),
        pools_payload=raw.get("pools"),
        pools_ref=remap(refs.get("pools")),
        coin_payload=raw.get("coin"),
        coin_ref=remap(refs.get("coin")),
        simple_price_payload=raw.get("simple_price"),
        simple_price_ref=remap(refs.get("simple_price")),
        comparables_payload=raw.get("comparables"),
        comparables_ref=remap(refs.get("comparables")),
        comparables_category_name=raw.get("comparables_category_name"),
        comparables_category_id=raw.get("comparables_category_id"),
        comparables_category_rung=raw.get("comparables_category_rung"),
        comparables_note=raw.get("comparables_note"),
        rpc_info=rpc_info,
        is_fixture=bool(raw.get("is_fixture", True)),
        reference_time=raw.get("reference_time"),
        warnings=[str(w) for w in _as_list(raw.get("warnings")) if w],
    )
    return bundle, log


# ---------------------------------------------------------------------------
# Extraction & Scoring (Pure / Offline-Testable)
# ---------------------------------------------------------------------------


def _extract_cg_authority(val: Any) -> tuple[bool | None, str, str | None]:
    """Return (is_active_bool_or_none, display_label, pubkey_or_none)."""
    if val is None:
        return None, NOT_AVAILABLE, None
    if isinstance(val, bool):
        return val, ("Active (yes)" if val else "Revoked (no)"), None
    s = str(val).strip()
    if not s:
        return None, NOT_AVAILABLE, None
    low = s.lower()
    if low in {"no", "false", "none", "null", "revoked", "disabled"}:
        return False, f"Revoked ({s})", None
    if low in {"unknown", "n/a", "na"}:
        return None, f"Unknown ({s})", None
    if low in {"yes", "true", "enabled", "active"}:
        return True, f"Active ({s})", None
    # Address string indicates an active authority pubkey
    label = f"Active ({s[:8]}...)" if len(s) > 12 else f"Active ({s})"
    return True, label, s


def _normalize_cg_authority(val: Any) -> tuple[bool | None, str]:
    """Return (is_active_bool_or_none, display_label)."""
    active, label, _ = _extract_cg_authority(val)
    return active, label


def _normalize_rpc_authority(
    available: bool, val: str | None
) -> tuple[bool | None, str]:
    if not available:
        return None, "RPC unavailable"
    if val is None or not str(val).strip():
        return False, "Revoked (null)"
    addr = str(val).strip()
    short = f"{addr[:6]}...{addr[-4:]}" if len(addr) > 12 else addr
    return True, f"Active ({short})"


def _compare_authority(
    cg_active: bool | None,
    rpc_available: bool,
    rpc_active: bool | None,
    cg_pubkey: str | None = None,
    rpc_pubkey: str | None = None,
) -> str:
    if not rpc_available or rpc_active is None:
        return "RPC unavailable"
    if cg_active is None:
        return "CoinGecko unavailable"
    if cg_active != rpc_active:
        return "DISAGREE"
    if not cg_active:
        return "AGREE"
    cg_pk = str(cg_pubkey).strip() if cg_pubkey else None
    rpc_pk = str(rpc_pubkey).strip() if rpc_pubkey else None
    if cg_pk and rpc_pk:
        return "AGREE" if cg_pk == rpc_pk else "DISAGREE"
    if not cg_pk:
        return "AGREE (state only; CoinGecko does not publish the authority pubkey)"
    return "AGREE"


def _extract_pools(
    bundle: TokenBundle, now_dt: datetime
) -> list[PoolInfo]:
    """Merge pools from /pools and /tokens/{mint}?include=top_pools."""
    by_addr: dict[str, dict[str, Any]] = {}

    # Seed from token?include=top_pools
    included = _as_list(_as_dict(bundle.token_payload).get("included"))
    for item in included:
        if not isinstance(item, dict):
            continue
        if item.get("type") and item.get("type") != "pool":
            continue
        attrs = _as_dict(item.get("attributes"))
        item_id = str(item.get("id") or "").removeprefix("solana_")
        addr = str(attrs.get("address") or item_id).strip()
        if addr:
            by_addr[addr] = {"item": item, "ref": bundle.token_ref}

    # Merge /pools (higher detail priority)
    pools_data = _as_list(_as_dict(bundle.pools_payload).get("data"))
    for item in pools_data:
        if not isinstance(item, dict):
            continue
        attrs = _as_dict(item.get("attributes"))
        item_id = str(item.get("id") or "").removeprefix("solana_")
        addr = str(attrs.get("address") or item_id).strip()
        if addr:
            by_addr[addr] = {"item": item, "ref": bundle.pools_ref}

    results: list[PoolInfo] = []
    for addr, rec in by_addr.items():
        item = _as_dict(rec["item"])
        attrs = _as_dict(item.get("attributes"))
        rel = _as_dict(item.get("relationships"))
        dex_id = _as_dict(_as_dict(rel.get("dex")).get("data")).get("id") or attrs.get("dex_id")
        dex = str(dex_id).strip() if dex_id else "unknown"
        name = str(attrs.get("name") or addr)
        reserve_usd = _to_float(attrs.get("reserve_in_usd"))
        vol_h24 = _to_float(_as_dict(attrs.get("volume_usd")).get("h24"))
        tx_h24 = _as_dict(_as_dict(attrs.get("transactions")).get("h24"))
        buys = _to_int(tx_h24.get("buys"))
        sells = _to_int(tx_h24.get("sells"))
        created_at = attrs.get("pool_created_at") if isinstance(attrs.get("pool_created_at"), str) else None
        created_dt = _parse_iso_dt(created_at)
        age_days = None
        if created_dt is not None:
            age_days = max(0.0, (now_dt - created_dt).total_seconds() / 86400.0)

        results.append(
            PoolInfo(
                address=addr,
                name=name,
                dex=dex,
                reserve_usd=reserve_usd,
                volume_24h_usd=vol_h24,
                buys_24h=buys,
                sells_24h=sells,
                pool_created_at=created_at,
                age_days=age_days,
                solscan_url=f"https://solscan.io/account/{addr}",
                source_ref=rec["ref"],
            )
        )

    results.sort(key=lambda p: p.reserve_usd if p.reserve_usd is not None else -1.0, reverse=True)
    return results


def _extract_ohlcv(bundle: TokenBundle) -> list[OhlcvPoint]:
    attrs = _data_attrs(bundle.ohlcv_payload)
    raw_list = _as_list(attrs.get("ohlcv_list"))
    points: list[OhlcvPoint] = []
    for row in raw_list:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        ts = _to_int(row[0])
        o, h, l, c, v = (
            _to_float(row[1]),
            _to_float(row[2]),
            _to_float(row[3]),
            _to_float(row[4]),
            _to_float(row[5]),
        )
        if ts is None or o is None or h is None or l is None or c is None or v is None:
            continue
        dt_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
        points.append(
            OhlcvPoint(
                timestamp=ts,
                date_str=dt_str,
                open=o,
                high=h,
                low=l,
                close=c,
                volume=v,
            )
        )
    points.sort(key=lambda pt: pt.timestamp)
    return points


def _compute_volatility_stats(
    points: list[OhlcvPoint], interval: str | None
) -> tuple[float | None, float | None, float | None, float | None]:
    """Return (daily_vol_pct, annualized_vol_pct, max_drawdown_pct, period_change_pct)."""
    if len(points) < 2:
        return None, None, None, None
    closes = [p.close for p in points if p.close > 0]
    if len(closes) < 2:
        return None, None, None, None

    period_change_pct = ((closes[-1] - closes[0]) / closes[0]) * 100.0

    # Max peak-to-trough drawdown across closes
    peak = closes[0]
    max_dd = 0.0
    for c in closes:
        if c > peak:
            peak = c
        if peak > 0:
            dd = (peak - c) / peak
            if dd > max_dd:
                max_dd = dd
    max_drawdown_pct = max_dd * 100.0

    log_returns = [
        math.log(closes[i] / closes[i - 1])
        for i in range(1, len(closes))
        if closes[i - 1] > 0 and closes[i] > 0
    ]
    if len(log_returns) < 2:
        return None, None, max_drawdown_pct, period_change_pct

    step_vol = statistics.stdev(log_returns)
    periods_per_year = 365.0 if interval != "4h" else (365.0 * 6.0)
    daily_equiv_vol = step_vol * (math.sqrt(6.0) if interval == "4h" else 1.0)
    annualized_vol = step_vol * math.sqrt(periods_per_year)
    return (
        daily_equiv_vol * 100.0,
        annualized_vol * 100.0,
        max_drawdown_pct,
        period_change_pct,
    )


def analyze_bundle(
    bundle: TokenBundle,
    source_log: SourceLog,
    now: datetime | None = None,
) -> AnalysisResult:
    """Run deterministic diligence extraction and 5-pillar risk scoring."""
    if now is not None:
        now_dt = now.astimezone(timezone.utc)
    elif bundle.reference_time:
        now_dt = _parse_iso_dt(bundle.reference_time) or datetime.now(timezone.utc)
    elif bundle.is_fixture and source_log.entries:
        parsed_times = [
            dt for dt in (_parse_iso_dt(e.fetched_at) for e in source_log.entries) if dt is not None
        ]
        now_dt = max(parsed_times) if parsed_times else datetime.now(timezone.utc)
    else:
        now_dt = datetime.now(timezone.utc)

    fetched_at = (
        bundle.reference_time
        or (source_log.entries[-1].fetched_at if source_log.entries else None)
        or utc_now_iso()
    )

    tok_attrs = _data_attrs(bundle.token_payload)
    info_raw = _as_dict(bundle.info_payload)
    info_attrs = _data_attrs(info_raw) if "data" in info_raw else info_raw
    coin = _as_dict(bundle.coin_payload)
    mkt = _as_dict(coin.get("market_data"))

    name = str(
        tok_attrs.get("name")
        or info_attrs.get("name")
        or coin.get("name")
        or bundle.query
    )
    symbol = str(
        tok_attrs.get("symbol")
        or info_attrs.get("symbol")
        or coin.get("symbol")
        or bundle.query
    ).upper()

    image_url = (
        tok_attrs.get("image_url")
        or info_attrs.get("image_url")
        or _as_dict(coin.get("image")).get("large")
    )
    decimals = _to_int(tok_attrs.get("decimals"))
    if decimals is None:
        decimals = _to_int(info_attrs.get("decimals"))
    if decimals is None and bundle.rpc_info and bundle.rpc_info.decimals is not None:
        decimals = bundle.rpc_info.decimals

    # Spot price
    sp_attrs = _data_attrs(bundle.simple_price_payload)
    price_val = _to_float(tok_attrs.get("price_usd"))
    price_ref = bundle.token_ref
    if price_val is None:
        price_val = _to_float(_as_dict(mkt.get("current_price")).get("usd"))
        price_ref = bundle.coin_ref
    if price_val is None:
        price_val = _to_float(_as_dict(sp_attrs.get("token_prices")).get(bundle.mint))
        price_ref = bundle.simple_price_ref
    price_metric = MetricValue(
        value=price_val,
        display=format_price(price_val),
        source_ref=price_ref if price_val is not None else "",
    )

    # 24h price change
    chg_24h = _to_float(_as_dict(tok_attrs.get("price_change_percentage")).get("h24"))
    chg_ref = bundle.token_ref
    if chg_24h is None:
        chg_24h = _to_float(mkt.get("price_change_percentage_24h"))
        chg_ref = bundle.coin_ref
    if chg_24h is None:
        chg_24h = _to_float(
            _as_dict(sp_attrs.get("h24_price_change_percentage")).get(bundle.mint)
        )
        chg_ref = bundle.simple_price_ref
    chg_metric = MetricValue(
        value=chg_24h,
        display=format_pct(chg_24h, signed=True),
        source_ref=chg_ref if chg_24h is not None else "",
    )

    # Market cap (prefer CoinGecko coin market_data if on-chain market_cap_usd absent)
    mcap_val = _to_float(tok_attrs.get("market_cap_usd"))
    mcap_ref = bundle.token_ref
    if mcap_val is None:
        mcap_val = _to_float(_as_dict(mkt.get("market_cap")).get("usd"))
        mcap_ref = bundle.coin_ref
    mcap_metric = MetricValue(
        value=mcap_val,
        display=format_usd(mcap_val),
        source_ref=mcap_ref if mcap_val is not None else "",
    )

    # FDV
    fdv_val = _to_float(tok_attrs.get("fdv_usd"))
    fdv_ref = bundle.token_ref
    if fdv_val is None:
        fdv_val = _to_float(_as_dict(mkt.get("fully_diluted_valuation")).get("usd"))
        fdv_ref = bundle.coin_ref
    fdv_metric = MetricValue(
        value=fdv_val,
        display=format_usd(fdv_val),
        source_ref=fdv_ref if fdv_val is not None else "",
    )

    # 24h volume
    vol_val = _to_float(_as_dict(tok_attrs.get("volume_usd")).get("h24"))
    vol_ref = bundle.token_ref
    if vol_val is None:
        vol_val = _to_float(_as_dict(mkt.get("total_volume")).get("usd"))
        vol_ref = bundle.coin_ref
    vol_metric = MetricValue(
        value=vol_val,
        display=format_usd(vol_val),
        source_ref=vol_ref if vol_val is not None else "",
    )

    # Market cap rank
    rank_val = _to_int(coin.get("market_cap_rank"))
    rank_metric = MetricValue(
        value=rank_val,
        display=f"#{rank_val}" if rank_val is not None else NOT_AVAILABLE,
        source_ref=bundle.coin_ref if rank_val is not None else "",
    )

    # Supply (UI adjusted if total_supply is raw base units or RPC uiAmountString)
    supply_ui: float | None = None
    supply_ref = ""
    if bundle.rpc_info and bundle.rpc_info.available and bundle.rpc_info.token_supply_ui:
        supply_ui = _to_float(bundle.rpc_info.token_supply_ui)
        supply_ref = _join_refs(*(bundle.rpc_info.source_refs or []))
    if supply_ui is None:
        raw_sup = _to_float(tok_attrs.get("total_supply"))
        if raw_sup is not None:
            if decimals is not None and decimals > 0 and raw_sup > 10**(decimals + 3):
                supply_ui = raw_sup / (10**decimals)
            else:
                supply_ui = raw_sup
            supply_ref = bundle.token_ref
    if supply_ui is None:
        supply_ui = _to_float(mkt.get("total_supply"))
        supply_ref = bundle.coin_ref
    supply_metric = MetricValue(
        value=supply_ui,
        display=format_number(supply_ui),
        source_ref=supply_ref if supply_ui is not None else "",
    )

    # Pools extraction
    pools = _extract_pools(bundle, now_dt)
    pools_ref = bundle.pools_ref or bundle.token_ref

    pool_reserves = [p.reserve_usd for p in pools if p.reserve_usd is not None]
    total_reserve_val = _to_float(tok_attrs.get("total_reserve_in_usd"))
    total_reserve_ref = bundle.token_ref
    if total_reserve_val is None and pool_reserves:
        total_reserve_val = sum(pool_reserves)
        total_reserve_ref = pools_ref
    total_reserve_metric = MetricValue(
        value=total_reserve_val,
        display=format_usd(total_reserve_val),
        source_ref=total_reserve_ref if total_reserve_val is not None else "",
    )

    reserve_to_mcap_pct: float | None = None
    if total_reserve_val is not None and mcap_val is not None and mcap_val > 0:
        reserve_to_mcap_pct = (total_reserve_val / mcap_val) * 100.0

    top_pool_share_pct: float | None = None
    if pool_reserves:
        pool_sum = sum(pool_reserves)
        if pool_sum > 0:
            top_pool_share_pct = (max(pool_reserves) / pool_sum) * 100.0

    # Holders extraction
    holders_info = _as_dict(info_attrs.get("holders"))
    dist_raw = _as_dict(holders_info.get("distribution_percentage"))
    distribution: dict[str, float | None] = {
        "top_10": _to_float(dist_raw.get("top_10")),
        "11_20": _to_float(dist_raw.get("11_20")),
        "21_40": _to_float(dist_raw.get("21_40")),
        "rest": _to_float(dist_raw.get("rest")),
    }
    dist_ref = bundle.info_ref if any(v is not None for v in distribution.values()) else ""

    top_holders_attrs = _data_attrs(bundle.top_holders_payload)
    top_holders: list[HolderRow] = []
    for idx, h in enumerate(_as_list(top_holders_attrs.get("holders")), start=1):
        if not isinstance(h, dict):
            continue
        addr = str(h.get("address") or "").strip()
        if not addr:
            continue
        top_holders.append(
            HolderRow(
                rank=_to_int(h.get("rank")) or idx,
                address=addr,
                label=str(h["label"]) if h.get("label") else None,
                amount=_to_float(h.get("amount")),
                percentage=_to_float(h.get("percentage")),
                value_usd=_to_float(h.get("value")),
                solscan_url=f"https://solscan.io/account/{addr}",
                source_ref=bundle.top_holders_ref,
            )
        )

    # Top-10 % fallback from top_holders list if distribution missing
    top_10_pct = distribution.get("top_10")
    top_10_ref = dist_ref
    if top_10_pct is None and top_holders:
        pcts = [h.percentage for h in top_holders[:10] if h.percentage is not None]
        if pcts:
            top_10_pct = sum(pcts)
            distribution["top_10"] = top_10_pct
            top_10_ref = bundle.top_holders_ref

    holders_chart_attrs = _data_attrs(bundle.holders_chart_payload)
    holders_chart: list[tuple[str, int]] = []
    for item in _as_list(holders_chart_attrs.get("token_holders_list")):
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            cnt = _to_int(item[1])
            if cnt is not None:
                holders_chart.append((str(item[0])[:10], cnt))

    holder_count = _to_int(holders_info.get("count"))
    holder_count_ref = bundle.info_ref if holder_count is not None else ""
    if holder_count is None and holders_chart:
        holder_count = holders_chart[-1][1]
        holder_count_ref = bundle.holders_chart_ref

    holder_trend_delta: int | None = None
    holder_trend_pct: float | None = None
    if len(holders_chart) >= 2 and holders_chart[0][1] > 0:
        first_c = holders_chart[0][1]
        last_c = holders_chart[-1][1]
        holder_trend_delta = last_c - first_c
        holder_trend_pct = (holder_trend_delta / first_c) * 100.0

    # OHLCV extraction & volatility
    ohlcv_points = _extract_ohlcv(bundle)
    daily_vol_pct, annualized_vol_pct, max_drawdown_pct, period_change_pct = (
        _compute_volatility_stats(ohlcv_points, bundle.ohlcv_interval)
    )
    turnover_24h_pct: float | None = None
    if vol_val is not None and mcap_val is not None and mcap_val > 0:
        turnover_24h_pct = (vol_val / mcap_val) * 100.0

    # Security & Solana RPC cross-check
    cg_mint_active, cg_mint_label, cg_mint_pk = _extract_cg_authority(
        info_attrs.get("mint_authority")
    )
    cg_freeze_active, cg_freeze_label, cg_freeze_pk = _extract_cg_authority(
        info_attrs.get("freeze_authority")
    )
    rpc_avail = bool(bundle.rpc_info and bundle.rpc_info.available)
    rpc_mint_raw = bundle.rpc_info.mint_authority if bundle.rpc_info else None
    rpc_freeze_raw = bundle.rpc_info.freeze_authority if bundle.rpc_info else None
    rpc_mint_active, rpc_mint_label = _normalize_rpc_authority(rpc_avail, rpc_mint_raw)
    rpc_freeze_active, rpc_freeze_label = _normalize_rpc_authority(rpc_avail, rpc_freeze_raw)
    mint_match = _compare_authority(
        cg_mint_active, rpc_avail, rpc_mint_active, cg_pubkey=cg_mint_pk, rpc_pubkey=rpc_mint_raw
    )
    freeze_match = _compare_authority(
        cg_freeze_active,
        rpc_avail,
        rpc_freeze_active,
        cg_pubkey=cg_freeze_pk,
        rpc_pubkey=rpc_freeze_raw,
    )
    rpc_refs = _join_refs(*(bundle.rpc_info.source_refs or [])) if bundle.rpc_info else ""
    cross_check = CrossCheckResult(
        cg_mint_authority=cg_mint_label,
        cg_freeze_authority=cg_freeze_label,
        rpc_mint_authority=rpc_mint_label,
        rpc_freeze_authority=rpc_freeze_label,
        mint_status=mint_match,
        freeze_status=freeze_match,
        cg_ref=bundle.info_ref if info_attrs else "",
        rpc_ref=rpc_refs,
    )

    honeypot_raw = info_attrs.get("is_honeypot")
    is_honeypot = str(honeypot_raw).strip().lower() if honeypot_raw is not None else None
    gt_score = _to_float(info_attrs.get("gt_score"))
    gt_verified = (
        bool(info_attrs["gt_verified"])
        if isinstance(info_attrs.get("gt_verified"), bool)
        else None
    )
    dev_holding_pct = _to_float(info_attrs.get("developer_holding_percentage"))

    websites = [str(w) for w in _as_list(info_attrs.get("websites")) if w]
    twitter_h = info_attrs.get("twitter_handle") if isinstance(info_attrs.get("twitter_handle"), str) else None
    tg_h = info_attrs.get("telegram_handle") if isinstance(info_attrs.get("telegram_handle"), str) else None
    discord_u = info_attrs.get("discord_url") if isinstance(info_attrs.get("discord_url"), str) else None
    socials = {
        "websites": websites,
        "twitter": [str(twitter_h)] if twitter_h else [],
        "telegram": [str(tg_h)] if tg_h else [],
        "discord": [str(discord_u)] if discord_u else [],
    }

    # Comparables
    self_cid_cf = str(bundle.coin_id or coin.get("id") or "").strip().casefold()
    comparables: list[ComparablePeer] = []
    for row in _as_list(bundle.comparables_payload):
        if not isinstance(row, dict):
            continue
        cid = str(row.get("id") or "")
        if self_cid_cf and cid.strip().casefold() == self_cid_cf:
            continue
        comparables.append(
            ComparablePeer(
                coin_id=cid,
                symbol=str(row.get("symbol") or "").upper(),
                name=str(row.get("name") or cid),
                price_usd=_to_float(row.get("current_price")),
                market_cap_usd=_to_float(row.get("market_cap")),
                price_change_24h_pct=_to_float(row.get("price_change_percentage_24h")),
                market_cap_rank=_to_int(row.get("market_cap_rank")),
                source_ref=bundle.comparables_ref,
            )
        )
    comparables = comparables[:6]
    comparables_note = bundle.comparables_note
    if not comparables and not comparables_note:
        comparables_note = f"{NOT_AVAILABLE} (no category peers returned)"
    category_rung = bundle.comparables_category_rung
    if category_rung is None and (bundle.comparables_category_name or bundle.comparables_category_id):
        prio = _category_priority(
            _norm_cat(bundle.comparables_category_name or ""),
            _norm_cat(bundle.comparables_category_id or ""),
        )
        category_rung = prio[0] if prio is not None else 2

    # -----------------------------------------------------------------------
    # Compute 5 Risk Sub-Scores
    # -----------------------------------------------------------------------
    subscores: list[SubScore] = []

    # 1. Liquidity
    liq_parts: list[tuple[float, float]] = []
    liq_inputs: list[SubScoreInput] = [
        SubScoreInput(
            "Total pool reserve USD",
            format_usd(total_reserve_val),
            total_reserve_metric.source_ref,
        ),
        SubScoreInput(
            "Reserve / market-cap ratio",
            format_pct(reserve_to_mcap_pct),
            _join_refs(total_reserve_metric.source_ref, mcap_metric.source_ref)
            if reserve_to_mcap_pct is not None
            else "",
        ),
        SubScoreInput(
            "Top-pool reserve share",
            format_pct(top_pool_share_pct),
            pools_ref if top_pool_share_pct is not None else "",
        ),
    ]
    if total_reserve_val is not None:
        log_res = math.log10(max(total_reserve_val, 1.0))
        depth_score = _clamp(((log_res - 3.7) / (7.7 - 3.7)) * 95.0 + 5.0)
        liq_parts.append((depth_score, 0.45))
        if reserve_to_mcap_pct is not None:
            ratio_score = _piecewise_score(
                reserve_to_mcap_pct,
                [(0.05, 10.0), (0.2, 30.0), (1.0, 55.0), (2.0, 70.0), (5.0, 85.0), (10.0, 100.0)],
            )
            liq_parts.append((ratio_score, 0.35))
        if top_pool_share_pct is not None:
            share_score = _piecewise_score(
                top_pool_share_pct,
                [(35.0, 95.0), (50.0, 80.0), (70.0, 60.0), (85.0, 40.0), (98.0, 20.0), (100.0, 15.0)],
            )
            liq_parts.append((share_score, 0.20))

    liq_score = _weighted_average(liq_parts) if total_reserve_val is not None else None
    if liq_score is None:
        liq_exp = "Insufficient data: no pool reserve figures were available from CoinGecko API."
    elif reserve_to_mcap_pct is not None and top_pool_share_pct is not None:
        liq_exp = (
            f"Driven by {format_usd(total_reserve_val)} in DEX reserves "
            f"({reserve_to_mcap_pct:.2f}% of market cap) with top-pool concentration at {top_pool_share_pct:.1f}%."
        )
    else:
        liq_exp = f"Driven by {format_usd(total_reserve_val)} in observed pool reserves (partial ratio/pool data)."
    subscores.append(
        SubScore(
            key="liquidity",
            title="Liquidity",
            score=liq_score,
            status="scored" if liq_score is not None else "insufficient data",
            inputs=liq_inputs,
            explanation=liq_exp,
        )
    )

    # 2. Holder Concentration
    hold_parts: list[tuple[float, float]] = []
    hold_inputs: list[SubScoreInput] = [
        SubScoreInput(
            "Top-10 holder share",
            format_pct(top_10_pct),
            top_10_ref if top_10_pct is not None else "",
        ),
        SubScoreInput(
            "Total holder count",
            format_number(holder_count),
            holder_count_ref,
        ),
        SubScoreInput(
            "30d holder count trend",
            f"{holder_trend_pct:+.2f}% ({holder_trend_delta:+,})"
            if holder_trend_pct is not None and holder_trend_delta is not None
            else NOT_AVAILABLE,
            bundle.holders_chart_ref if holder_trend_pct is not None else "",
        ),
    ]
    if top_10_pct is not None:
        conc_score = _piecewise_score(
            top_10_pct,
            [(15.0, 95.0), (25.0, 80.0), (40.0, 60.0), (55.0, 40.0), (75.0, 20.0), (90.0, 5.0)],
        )
        hold_parts.append((conc_score, 0.75 if holder_trend_pct is not None else 1.0))
    if holder_trend_pct is not None:
        trend_score = _piecewise_score(
            holder_trend_pct,
            [(-15.0, 20.0), (-5.0, 45.0), (0.0, 65.0), (5.0, 80.0), (15.0, 95.0)],
        )
        hold_parts.append((trend_score, 0.25))

    hold_score = _weighted_average(hold_parts)
    if hold_score is None:
        hold_exp = "Insufficient data: neither top-10 holder share nor holder-count history was returned."
    elif top_10_pct is not None and holder_trend_pct is not None:
        hold_exp = (
            f"Top 10 wallets hold {top_10_pct:.2f}% of supply while total holders shifted "
            f"{holder_trend_pct:+.2f}% over the 30-day window."
        )
    elif top_10_pct is not None:
        hold_exp = (
            f"Scored solely from top-10 concentration ({top_10_pct:.2f}%) because 30d holder trend was unavailable."
        )
    else:
        hold_exp = f"Scored from 30d holder count trend ({holder_trend_pct:+.2f}%); top-10 concentration unavailable."
    subscores.append(
        SubScore(
            key="holder_concentration",
            title="Holder Concentration",
            score=hold_score,
            status="scored" if hold_score is not None else "insufficient data",
            inputs=hold_inputs,
            explanation=hold_exp,
        )
    )

    # 3. Market Stability
    stab_parts: list[tuple[float, float]] = []
    stab_inputs: list[SubScoreInput] = [
        SubScoreInput(
            "Annualized realized volatility",
            format_pct(annualized_vol_pct),
            bundle.ohlcv_ref if annualized_vol_pct is not None else "",
        ),
        SubScoreInput(
            "Max drawdown (window)",
            format_pct(max_drawdown_pct),
            bundle.ohlcv_ref if max_drawdown_pct is not None else "",
        ),
        SubScoreInput(
            "Window price change",
            format_pct(period_change_pct, signed=True),
            bundle.ohlcv_ref if period_change_pct is not None else "",
        ),
        SubScoreInput(
            "24h volume / market cap turnover",
            format_pct(turnover_24h_pct),
            _join_refs(vol_metric.source_ref, mcap_metric.source_ref)
            if turnover_24h_pct is not None
            else "",
        ),
    ]
    if len(ohlcv_points) >= 5 and annualized_vol_pct is not None and max_drawdown_pct is not None:
        vol_score = _piecewise_score(
            annualized_vol_pct,
            [(30.0, 95.0), (60.0, 75.0), (100.0, 55.0), (150.0, 35.0), (250.0, 10.0)],
        )
        dd_score = _piecewise_score(
            max_drawdown_pct,
            [(10.0, 95.0), (20.0, 80.0), (35.0, 55.0), (50.0, 35.0), (75.0, 10.0)],
        )
        stab_parts.append((vol_score, 0.45))
        stab_parts.append((dd_score, 0.35))
        if turnover_24h_pct is not None:
            turn_score = _piecewise_score(
                turnover_24h_pct,
                [(0.2, 30.0), (1.0, 65.0), (3.0, 85.0), (20.0, 95.0), (40.0, 85.0), (150.0, 45.0)],
            )
            stab_parts.append((turn_score, 0.20))

    stab_score = _weighted_average(stab_parts)
    if stab_score is None:
        stab_exp = "Insufficient data: at least 5 OHLCV candles are required to compute realized volatility and drawdown."
    else:
        stab_exp = (
            f"Reflects {annualized_vol_pct:.1f}% annualized volatility and a "
            f"{max_drawdown_pct:.1f}% peak-to-trough drawdown across {len(ohlcv_points)} candles."
        )
    subscores.append(
        SubScore(
            key="market_stability",
            title="Market Stability",
            score=stab_score,
            status="scored" if stab_score is not None else "insufficient data",
            inputs=stab_inputs,
            explanation=stab_exp,
        )
    )

    # 4. Security Flags
    sec_parts: list[tuple[float, float]] = []
    effective_mint_active = rpc_mint_active if rpc_mint_active is not None else cg_mint_active
    effective_freeze_active = (
        rpc_freeze_active if rpc_freeze_active is not None else cg_freeze_active
    )

    sec_inputs: list[SubScoreInput] = [
        SubScoreInput(
            "Mint authority (CG / RPC)",
            f"{cg_mint_label} / {rpc_mint_label} [{mint_match}]",
            _join_refs(cross_check.cg_ref, cross_check.rpc_ref),
        ),
        SubScoreInput(
            "Freeze authority (CG / RPC)",
            f"{cg_freeze_label} / {rpc_freeze_label} [{freeze_match}]",
            _join_refs(cross_check.cg_ref, cross_check.rpc_ref),
        ),
        SubScoreInput(
            "Honeypot flag",
            is_honeypot if is_honeypot is not None else NOT_AVAILABLE,
            bundle.info_ref if is_honeypot is not None else "",
        ),
        SubScoreInput(
            "GeckoTerminal score (gt_score)",
            f"{gt_score:.2f}/100" if gt_score is not None else NOT_AVAILABLE,
            bundle.info_ref if gt_score is not None else "",
        ),
        SubScoreInput(
            "Developer holding %",
            format_pct(dev_holding_pct),
            bundle.info_ref if dev_holding_pct is not None else "",
        ),
    ]
    if effective_mint_active is not None:
        sec_parts.append((20.0 if effective_mint_active else 100.0, 0.30))
    if effective_freeze_active is not None:
        sec_parts.append((20.0 if effective_freeze_active else 100.0, 0.25))
    if is_honeypot is not None:
        hp_map = {"no": 100.0, "unknown": 65.0, "yes": 0.0}
        sec_parts.append((hp_map.get(is_honeypot, 65.0), 0.15))
    if gt_score is not None:
        sec_parts.append((_clamp(gt_score), 0.20))
    if dev_holding_pct is not None:
        dev_score = _piecewise_score(
            dev_holding_pct,
            [(1.0, 95.0), (5.0, 75.0), (15.0, 45.0), (35.0, 15.0)],
        )
        sec_parts.append((dev_score, 0.10))

    sec_score = _weighted_average(sec_parts)
    discrepancy = mint_match == "DISAGREE" or freeze_match == "DISAGREE"
    if sec_score is not None and discrepancy:
        sec_score = round(max(0.0, sec_score - 15.0), 1)

    if sec_score is None:
        sec_exp = "Insufficient data: neither CoinGecko token info nor Solana RPC mint state was available."
    elif discrepancy:
        sec_exp = "Penalized for a mismatch between CoinGecko security metadata and live Solana RPC mint/freeze authority."
    else:
        mint_word = "revoked" if effective_mint_active is False else ("active" if effective_mint_active else "unknown")
        freeze_word = "revoked" if effective_freeze_active is False else ("active" if effective_freeze_active else "unknown")
        gt_note = f" and gt_score {gt_score:.1f}/100" if gt_score is not None else ""
        sec_exp = f"Mint authority is {mint_word} and freeze authority is {freeze_word}{gt_note}."
    subscores.append(
        SubScore(
            key="security_flags",
            title="Security Flags",
            score=sec_score,
            status="scored" if sec_score is not None else "insufficient data",
            inputs=sec_inputs,
            explanation=sec_exp,
        )
    )

    # 5. Maturity & Presence
    mat_parts: list[tuple[float, float]] = []
    ages = [p.age_days for p in pools if p.age_days is not None]
    oldest_age_days = max(ages) if ages else None
    pool_count = len(pools) if (bundle.pools_payload is not None or bool(pools)) else None
    social_channels = (
        (1 if websites else 0)
        + (1 if twitter_h else 0)
        + (1 if (tg_h or discord_u) else 0)
    )
    has_info_presence = bool(info_attrs)

    mat_inputs: list[SubScoreInput] = [
        SubScoreInput(
            "Oldest pool age",
            f"{oldest_age_days:.1f} days" if oldest_age_days is not None else NOT_AVAILABLE,
            pools_ref if oldest_age_days is not None else "",
        ),
        SubScoreInput(
            "Observed DEX pools",
            str(pool_count) if pool_count is not None else NOT_AVAILABLE,
            pools_ref if pool_count is not None else "",
        ),
        SubScoreInput(
            "CoinGecko market cap rank",
            rank_metric.display,
            rank_metric.source_ref,
        ),
        SubScoreInput(
            "GeckoTerminal verified",
            ("Yes" if gt_verified else "No") if gt_verified is not None else NOT_AVAILABLE,
            bundle.info_ref if gt_verified is not None else "",
        ),
        SubScoreInput(
            "Web & social channels",
            f"{social_channels}/3 categories present" if has_info_presence else NOT_AVAILABLE,
            bundle.info_ref if has_info_presence else "",
        ),
    ]

    if oldest_age_days is not None:
        age_score = _piecewise_score(
            oldest_age_days,
            [(7.0, 10.0), (30.0, 35.0), (90.0, 55.0), (180.0, 70.0), (365.0, 85.0), (730.0, 100.0)],
        )
        mat_parts.append((age_score, 0.30))
    if pool_count is not None:
        p_score = _piecewise_score(
            float(pool_count),
            [(1.0, 25.0), (2.0, 45.0), (5.0, 65.0), (10.0, 80.0), (20.0, 95.0)],
        )
        mat_parts.append((p_score, 0.20))
    if rank_val is not None:
        r_score = _piecewise_score(
            float(rank_val),
            [(50.0, 100.0), (150.0, 85.0), (300.0, 70.0), (600.0, 55.0), (1500.0, 35.0), (3000.0, 20.0)],
        )
        mat_parts.append((r_score, 0.25))
    if gt_verified is not None:
        mat_parts.append((100.0 if gt_verified else 40.0, 0.10))
    if has_info_presence:
        soc_map = {0: 20.0, 1: 50.0, 2: 75.0, 3: 95.0}
        mat_parts.append((soc_map[social_channels], 0.15))

    mat_score = _weighted_average(mat_parts)
    if mat_score is None:
        mat_exp = "Insufficient data: pool ages, market cap rank, and verification metadata were unavailable."
    else:
        parts_txt: list[str] = []
        if pool_count is None:
            parts_txt.append("pool count unknown")
        else:
            if oldest_age_days is not None:
                parts_txt.append(f"{oldest_age_days:.0f}-day oldest pool")
            parts_txt.append(f"{pool_count} observed pools")
        rank_txt = (
            f"market cap rank #{rank_val}"
            if rank_val is not None
            else "market cap rank unavailable"
        )
        parts_txt.append(rank_txt)
        if len(parts_txt) == 2:
            mat_exp = f"Driven by {parts_txt[0]} and {parts_txt[1]}."
        else:
            mat_exp = f"Driven by {', '.join(parts_txt[:-1])}, and {parts_txt[-1]}."
    subscores.append(
        SubScore(
            key="maturity_presence",
            title="Maturity & Presence",
            score=mat_score,
            status="scored" if mat_score is not None else "insufficient data",
            inputs=mat_inputs,
            explanation=mat_exp,
        )
    )

    # Composite
    available_scores = [s.score for s in subscores if s.score is not None]
    scored_pillars = len(available_scores)
    total_pillars = len(subscores)
    composite_score = (
        round(sum(available_scores) / scored_pillars, 1)
        if available_scores
        else None
    )
    verdict_band = verdict_band_for_score(composite_score, available_pillars=scored_pillars)

    # "What would change this assessment"
    what_would_change: list[str] = []
    missing_pillars = [s.title for s in subscores if s.score is None]
    if missing_pillars:
        what_would_change.append(
            f"Populating missing CoinGecko endpoints for {', '.join(missing_pillars)} would allow full 5-pillar scoring."
        )
    if holder_trend_pct is None and top_10_pct is not None:
        what_would_change.append(
            "Obtaining 30-day holder-count history (holders_chart) would verify whether wallet adoption is expanding or shrinking."
        )
    if effective_mint_active is True or effective_freeze_active is True:
        what_would_change.append(
            "Revoking active mint or freeze authority (or verifying transparent multisig governance) would materially improve the Security Flags score."
        )
    if discrepancy or not rpc_avail:
        what_would_change.append(
            "Re-running against a healthy Solana RPC node to reconcile CoinGecko vs on-chain authority state would resolve verification uncertainty."
        )
    if top_10_pct is not None and top_10_pct > 35.0:
        what_would_change.append(
            f"Labeling CEX/custody vaults or seeing top-10 concentration drop below 35% (currently {top_10_pct:.1f}%) would lower Holder Concentration risk."
        )
    if top_pool_share_pct is not None and top_pool_share_pct > 60.0:
        what_would_change.append(
            f"Deeper liquidity across secondary DEX pools (reducing top-pool share below 60% from {top_pool_share_pct:.1f}%) would strengthen Liquidity resilience."
        )
    if annualized_vol_pct is not None and annualized_vol_pct > 90.0:
        what_would_change.append(
            f"Sustained compression of annualized volatility below 90% (currently {annualized_vol_pct:.1f}%) and tighter drawdowns would raise Market Stability."
        )
    if not what_would_change:
        what_would_change.append(
            "Sharp drops in DEX reserve depth, spikes in top-10 wallet concentration, or program authority changes would trigger a downgrade."
        )
    if len(what_would_change) < 3:
        what_would_change.append(
            "Ongoing monitoring of 24h buy/sell order-flow balance and category peer relative valuation could shift relative positioning."
        )

    return AnalysisResult(
        query=bundle.query,
        mint=bundle.mint,
        coin_id=bundle.coin_id,
        name=name,
        symbol=symbol,
        image_url=image_url,
        decimals=decimals,
        solscan_token_url=f"https://solscan.io/token/{bundle.mint}",
        fetched_at=fetched_at,
        is_fixture=bundle.is_fixture,
        resolution_method=bundle.resolution_method,
        resolution_ref=_join_refs(*bundle.resolution_refs),
        price_usd=price_metric,
        price_change_24h_pct=chg_metric,
        market_cap_usd=mcap_metric,
        fdv_usd=fdv_metric,
        volume_24h_usd=vol_metric,
        total_reserve_usd=total_reserve_metric,
        total_supply_ui=supply_metric,
        market_cap_rank=rank_metric,
        composite_score=composite_score,
        verdict_band=verdict_band,
        subscores=subscores,
        ohlcv_interval=bundle.ohlcv_interval,
        ohlcv_points=ohlcv_points,
        ohlcv_ref=bundle.ohlcv_ref,
        daily_vol_pct=daily_vol_pct,
        annualized_vol_pct=annualized_vol_pct,
        max_drawdown_pct=max_drawdown_pct,
        period_change_pct=period_change_pct,
        turnover_24h_pct=turnover_24h_pct,
        pools=pools,
        reserve_to_mcap_pct=reserve_to_mcap_pct,
        top_pool_share_pct=top_pool_share_pct,
        pools_ref=pools_ref,
        holder_count=holder_count,
        holder_count_ref=holder_count_ref,
        distribution=distribution,
        distribution_ref=dist_ref,
        top_holders=top_holders,
        top_holders_ref=bundle.top_holders_ref,
        holders_chart=holders_chart,
        holders_chart_ref=bundle.holders_chart_ref,
        holder_trend_delta=holder_trend_delta,
        holder_trend_pct=holder_trend_pct,
        cross_check=cross_check,
        rpc_info=bundle.rpc_info,
        is_honeypot=is_honeypot,
        honeypot_ref=bundle.info_ref if is_honeypot is not None else "",
        gt_score=gt_score,
        gt_score_ref=bundle.info_ref if gt_score is not None else "",
        gt_verified=gt_verified,
        developer_holding_pct=dev_holding_pct,
        dev_holding_ref=bundle.info_ref if dev_holding_pct is not None else "",
        socials=socials,
        info_ref=bundle.info_ref,
        category_name=bundle.comparables_category_name,
        category_id=bundle.comparables_category_id,
        comparables=comparables,
        comparables_note=comparables_note,
        comparables_ref=bundle.comparables_ref,
        what_would_change=what_would_change,
        source_log=source_log,
        scored_pillars=scored_pillars,
        total_pillars=total_pillars,
        category_rung=category_rung,
        warnings=list(bundle.warnings),
    )
