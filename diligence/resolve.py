"""Solana mint address validation and ticker-to-mint/coin_id resolution."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from diligence.client import ApiAuthError, CoinGeckoClient, SourceLog


_BASE58_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_BASE58_INDEX = {ch: idx for idx, ch in enumerate(_BASE58_ALPHABET)}
_BASE58_ADDR_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")


class TokenResolutionError(Exception):
    """Raised when an input ticker or address cannot be resolved to a Solana token."""


@dataclass
class ResolvedToken:
    """Resolved Solana token identity and optional pre-fetched payloads."""

    query: str
    mint: str
    coin_id: str | None = None
    name: str | None = None
    symbol: str | None = None
    resolution_method: str = ""
    source_refs: list[str] = field(default_factory=list)
    coin_payload: dict[str, Any] | None = None
    token_payload: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)


def decode_base58(value: str) -> bytes:
    """Decode a base58 string into raw bytes, preserving leading '1' zero bytes."""
    s = value.strip()
    if not s:
        raise ValueError("Empty base58 string")
    leading_zeros = 0
    for ch in s:
        if ch == "1":
            leading_zeros += 1
        else:
            break
    num = 0
    for ch in s:
        digit = _BASE58_INDEX.get(ch)
        if digit is None:
            raise ValueError(f"Invalid base58 character: {ch!r}")
        num = num * 58 + digit
    raw = b"" if num == 0 else num.to_bytes((num.bit_length() + 7) // 8, "big")
    return b"\x00" * leading_zeros + raw


def is_solana_address(value: str) -> bool:
    """Return True if value is a valid 32-byte base58 Solana address (32-44 chars)."""
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    if _BASE58_ADDR_RE.fullmatch(cleaned) is None:
        return False
    # Note: a 32-byte base58-valid address is only length-valid, not proof of an
    # existing on-chain account; existence is proven by API/RPC responses.
    try:
        return len(decode_base58(cleaned)) == 32
    except ValueError:
        return False


def _strip_solana_prefix(token_id: str | None) -> str | None:
    if not isinstance(token_id, str):
        return None
    cleaned = token_id.removeprefix("solana_").strip()
    return cleaned if is_solana_address(cleaned) else None


def _rank_search_candidates(coins: list[dict[str, Any]], query: str) -> list[dict[str, Any]]:
    q_low = query.strip().casefold()

    def sort_key(coin: dict[str, Any]) -> tuple[int, int]:
        sym = str(coin.get("symbol") or "").strip().casefold()
        cid = str(coin.get("id") or "").strip().casefold()
        name = str(coin.get("name") or "").strip().casefold()
        if sym == q_low:
            tier = 0
        elif cid == q_low:
            tier = 1
        elif name == q_low:
            tier = 2
        else:
            tier = 3
        rank = coin.get("market_cap_rank")
        rank_val = rank if isinstance(rank, int) and not isinstance(rank, bool) and rank > 0 else 10**9
        return (tier, rank_val)

    return sorted(coins, key=sort_key)


def _matches_pool_query(q_cf: str, symbol: str, name: str) -> bool:
    """Return True iff symbol casefold-equals query or name matches/contains query as a whole word."""
    if not q_cf:
        return False
    if symbol.strip().casefold() == q_cf:
        return True
    name_cf = name.strip().casefold()
    if not name_cf:
        return False
    if name_cf == q_cf:
        return True
    return re.search(rf"(?<!\w){re.escape(q_cf)}(?!\w)", name_cf) is not None


def _extract_mint_from_pool_search(
    payload: dict[str, Any], query: str
) -> tuple[str | None, str | None, str | None]:
    """Extract (mint, name, symbol) from /onchain/search/pools response only on base-token match."""
    q_cf = query.strip().casefold()
    if not q_cf:
        return None, None, None

    included = payload.get("included") if isinstance(payload.get("included"), list) else []
    included_tokens: dict[str, tuple[str, str, str]] = {}
    for item in included:
        if not isinstance(item, dict):
            continue
        attrs = item.get("attributes") if isinstance(item.get("attributes"), dict) else {}
        addr = str(attrs.get("address") or _strip_solana_prefix(item.get("id")) or "").strip()
        if not is_solana_address(addr):
            continue
        sym = str(attrs.get("symbol") or "").strip()
        name = str(attrs.get("name") or "").strip()
        entry = (addr, name, sym)
        item_id = item.get("id")
        if isinstance(item_id, str) and item_id.strip():
            included_tokens[item_id.strip()] = entry
        included_tokens[addr] = entry

    pools = payload.get("data") if isinstance(payload.get("data"), list) else []
    for pool in pools:
        if not isinstance(pool, dict):
            continue
        attrs = pool.get("attributes") if isinstance(pool.get("attributes"), dict) else {}
        rel = pool.get("relationships") if isinstance(pool.get("relationships"), dict) else {}
        base_rel = rel.get("base_token") if isinstance(rel.get("base_token"), dict) else {}
        base_data = base_rel.get("data") if isinstance(base_rel.get("data"), dict) else {}
        base_id = base_data.get("id")
        base_mint = _strip_solana_prefix(base_id)
        if not base_mint:
            continue

        base_tok = (
            included_tokens.get(str(base_id).strip()) if isinstance(base_id, str) else None
        ) or included_tokens.get(base_mint)
        if base_tok is not None and (base_tok[1] or base_tok[2]):
            if _matches_pool_query(q_cf, base_tok[2], base_tok[1]):
                return base_mint, base_tok[1] or None, base_tok[2] or None
            continue

        pool_name = str(attrs.get("name") or "")
        parts = [p.strip() for p in pool_name.split("/") if p.strip()]
        if parts and _matches_pool_query(q_cf, parts[0], parts[0]):
            return base_mint, None, parts[0]

    if not pools:
        for addr, name, sym in included_tokens.values():
            if _matches_pool_query(q_cf, sym, name):
                return addr, name or None, sym or None

    return None, None, None


def resolve_token(
    query: str,
    client: CoinGeckoClient,
    source_log: SourceLog | None = None,
) -> ResolvedToken:
    """Resolve a ticker (e.g. BONK) or Solana mint address to (mint, coin_id)."""
    log = source_log if source_log is not None else SourceLog()
    cleaned = (query or "").strip()
    if not cleaned:
        raise TokenResolutionError("Token ticker or Solana mint address is required.")

    if is_solana_address(cleaned):
        res = client.get(
            f"/onchain/networks/solana/tokens/{cleaned}",
            params={"include": "top_pools"},
            source_log=log,
            raise_on_auth=True,
        )
        if res.ok and isinstance(res.data, dict):
            data_obj = res.data.get("data") if isinstance(res.data.get("data"), dict) else {}
            attrs = data_obj.get("attributes") if isinstance(data_obj.get("attributes"), dict) else {}
            return ResolvedToken(
                query=cleaned,
                mint=cleaned,
                coin_id=attrs.get("coingecko_coin_id") or None,
                name=attrs.get("name") or None,
                symbol=attrs.get("symbol") or None,
                resolution_method="direct_address",
                source_refs=[res.source_entry.key],
                token_payload=res.data,
            )
        # Keep the direct address even if GeckoTerminal returned 404/network error so
        # downstream calls (e.g. /info or Solana RPC) can still produce a partial memo
        # or clearly report unavailable data.
        return ResolvedToken(
            query=cleaned,
            mint=cleaned,
            resolution_method="direct_address",
            source_refs=[res.source_entry.key],
            token_payload=None,
        )

    refs: list[str] = []
    search_res = client.get(
        "/search",
        params={"query": cleaned},
        source_log=log,
        raise_on_auth=True,
    )
    refs.append(search_res.source_entry.key)

    fallback_coin_id: str | None = None
    if search_res.ok and isinstance(search_res.data, dict):
        coins = search_res.data.get("coins") if isinstance(search_res.data.get("coins"), list) else []
        ranked = _rank_search_candidates([c for c in coins if isinstance(c, dict)], cleaned)
        top_candidates = ranked[:5]
        solana_matches: list[tuple[dict[str, Any], dict[str, Any], str]] = []
        winner_sym_cf: str | None = None

        for idx, cand in enumerate(top_candidates):
            cid = cand.get("id")
            if not cid:
                continue
            cand_sym_cf = str(cand.get("symbol") or "").strip().casefold()
            if winner_sym_cf is not None and cand_sym_cf != winner_sym_cf:
                continue
            if idx == 0 and cand_sym_cf == cleaned.casefold():
                fallback_coin_id = str(cid)
            coin_res = client.get(
                f"/coins/{cid}",
                params={
                    "localization": "false",
                    "tickers": "false",
                    "market_data": "true",
                    "community_data": "false",
                    "developer_data": "false",
                },
                source_log=log,
                raise_on_auth=True,
            )
            refs.append(coin_res.source_entry.key)
            if not coin_res.ok or not isinstance(coin_res.data, dict):
                continue
            platforms = (
                coin_res.data.get("platforms")
                if isinstance(coin_res.data.get("platforms"), dict)
                else {}
            )
            sol_mint = str(platforms.get("solana") or "").strip()
            if is_solana_address(sol_mint):
                solana_matches.append((cand, coin_res.data, sol_mint))
                if winner_sym_cf is None:
                    winner_sym_cf = str(
                        coin_res.data.get("symbol") or cand.get("symbol") or ""
                    ).strip().casefold()
                    has_more_same_sym = any(
                        str(other.get("symbol") or "").strip().casefold() == winner_sym_cf
                        for other in top_candidates[idx + 1 :]
                    )
                    if not winner_sym_cf or not has_more_same_sym:
                        break

        if solana_matches:
            best_cand, best_coin, best_mint = solana_matches[0]
            best_sym = str(best_coin.get("symbol") or best_cand.get("symbol") or "").strip()
            best_name = str(best_coin.get("name") or best_cand.get("name") or best_cand.get("id") or "").strip()
            same_sym_matches = [
                m
                for m in solana_matches
                if str(m[1].get("symbol") or m[0].get("symbol") or "").strip().casefold()
                == best_sym.casefold()
            ]
            warnings: list[str] = []
            if best_sym and len(same_sym_matches) >= 2:
                warnings.append(
                    f"Ambiguous ticker: {len(same_sym_matches)} Solana tokens share symbol "
                    f"{best_sym.upper()}; using highest market-cap match {best_name} "
                    f"({best_mint}). Pass the mint address to disambiguate."
                )
            return ResolvedToken(
                query=cleaned,
                mint=best_mint,
                coin_id=str(best_cand.get("id")),
                name=best_coin.get("name") or best_cand.get("name"),
                symbol=best_coin.get("symbol") or best_cand.get("symbol"),
                resolution_method="coingecko_search_platform",
                source_refs=refs,
                coin_payload=best_coin,
                warnings=warnings,
            )

    pool_res = client.get(
        "/onchain/search/pools",
        params={"query": cleaned, "network": "solana"},
        source_log=log,
        raise_on_auth=True,
    )
    refs.append(pool_res.source_entry.key)
    if pool_res.ok and isinstance(pool_res.data, dict):
        mint, p_name, p_sym = _extract_mint_from_pool_search(pool_res.data, cleaned)
        if mint:
            return ResolvedToken(
                query=cleaned,
                mint=mint,
                coin_id=fallback_coin_id,
                name=p_name,
                symbol=p_sym,
                resolution_method="onchain_pool_search",
                source_refs=refs,
            )

    if search_res.status in (401, 403) or pool_res.status in (401, 403):
        raise ApiAuthError(
            "CoinGecko rejected the API key during token resolution. "
            "Verify COINGECKO_API_KEY and COINGECKO_PLAN."
        )

    if pool_res.ok and isinstance(pool_res.data, dict):
        raise TokenResolutionError(
            f"Token {cleaned!r} could not be resolved to a Solana mint address "
            "(no CoinGecko Solana platform match and no Solana pool base-token symbol/name match)."
        )

    raise TokenResolutionError(
        f"Token {cleaned!r} could not be resolved to a Solana mint address (404 / no Solana match)."
    )
