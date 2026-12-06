"""Independent Solana JSON-RPC client for mint and freeze authority cross-checks."""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

from diligence.client import SourceEntry, SourceLog, utc_now_iso


DEFAULT_SOLANA_RPC_URL = "https://api.mainnet-beta.solana.com"


@dataclass
class RpcMintInfo:
    """Parsed SPL mint account data from Solana RPC getAccountInfo."""

    available: bool
    mint: str
    owner: str | None = None
    mint_authority: str | None = None
    freeze_authority: str | None = None
    decimals: int | None = None
    supply_raw: str | None = None
    is_initialized: bool | None = None
    token_supply_ui: str | None = None
    slot: int | None = None
    error: str | None = None
    source_refs: list[str] | None = None


def _build_rpc_mint_info(
    mint: str,
    value: Any,
    supply_ui: str | None,
    slot_val: int | None,
    refs: list[str],
    not_found_error: str,
) -> RpcMintInfo:
    """Validate and extract SPL mint fields from an RPC account value object."""
    if not isinstance(value, dict):
        return RpcMintInfo(
            available=False,
            mint=mint,
            slot=slot_val,
            token_supply_ui=supply_ui,
            error=not_found_error,
            source_refs=refs,
        )

    owner = value.get("owner")
    data_obj = value.get("data")
    parsed_data = data_obj.get("parsed") if isinstance(data_obj, dict) else None
    if not isinstance(parsed_data, dict):
        return RpcMintInfo(
            available=False,
            mint=mint,
            owner=owner,
            slot=slot_val,
            token_supply_ui=supply_ui,
            error="account is not an SPL mint (parsed type=unknown)",
            source_refs=refs,
        )

    parsed_type = parsed_data.get("type")
    if parsed_type != "mint":
        type_desc = str(parsed_type) if parsed_type is not None else "unknown"
        return RpcMintInfo(
            available=False,
            mint=mint,
            owner=owner,
            slot=slot_val,
            token_supply_ui=supply_ui,
            error=f"account is not an SPL mint (parsed type={type_desc})",
            source_refs=refs,
        )

    info = parsed_data.get("info")
    if not isinstance(info, dict) or not info:
        return RpcMintInfo(
            available=False,
            mint=mint,
            owner=owner,
            slot=slot_val,
            token_supply_ui=supply_ui,
            error="account is not an SPL mint (missing parsed info)",
            source_refs=refs,
        )

    decimals_raw = info.get("decimals")
    decimals = int(decimals_raw) if isinstance(decimals_raw, int) and not isinstance(decimals_raw, bool) else None
    is_init = info.get("isInitialized")
    return RpcMintInfo(
        available=True,
        mint=mint,
        owner=owner,
        mint_authority=info.get("mintAuthority"),
        freeze_authority=info.get("freezeAuthority"),
        decimals=decimals,
        supply_raw=str(info.get("supply")) if info.get("supply") is not None else None,
        is_initialized=bool(is_init) if is_init is not None else None,
        token_supply_ui=supply_ui,
        slot=slot_val,
        error=None,
        source_refs=refs,
    )


class SolanaRpcClient:
    """Lightweight stdlib JSON-RPC client for Solana mainnet verification."""

    def __init__(
        self,
        rpc_url: str | None = None,
        timeout: float = 10.0,
    ) -> None:
        env_url = os.environ.get("SOLANA_RPC_URL", "").strip()
        self.rpc_url = (rpc_url or env_url or DEFAULT_SOLANA_RPC_URL).strip()
        self.timeout = timeout

    def _call(
        self,
        method: str,
        params: list[Any],
        source_log: SourceLog | None = None,
    ) -> tuple[bool, Any, SourceEntry, str | None]:
        log = source_log if source_log is not None else SourceLog()
        endpoint = f"RPC POST {method}"
        body = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        ).encode("utf-8")
        req = urllib.request.Request(
            self.rpc_url,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "solana-token-diligence/0.1",
            },
        )
        fetched_at = utc_now_iso()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status = getattr(resp, "status", 200)
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw)
                if not isinstance(parsed, dict):
                    err = "Malformed JSON-RPC response"
                    entry = log.record("Solana RPC", endpoint, "error", fetched_at, note=err)
                    return False, None, entry, err
                if parsed.get("error"):
                    err = f"RPC error: {parsed['error']}"
                    entry = log.record("Solana RPC", endpoint, "error", fetched_at, note=err)
                    return False, None, entry, err
                entry = log.record("Solana RPC", endpoint, status, fetched_at)
                return True, parsed.get("result"), entry, None
        except urllib.error.HTTPError as exc:
            err = f"HTTP {exc.code}: {exc.reason}"
            entry = log.record("Solana RPC", endpoint, exc.code, fetched_at, note=err)
            return False, None, entry, err
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            err = f"RPC unavailable: {exc}"
            entry = log.record("Solana RPC", endpoint, "unavailable", fetched_at, note=err)
            return False, None, entry, err

    def get_mint_info(
        self, mint: str, source_log: SourceLog | None = None
    ) -> dict[str, Any]:
        """Call getAccountInfo with jsonParsed encoding for an SPL token mint."""
        ok, result, entry, err = self._call(
            "getAccountInfo", [mint, {"encoding": "jsonParsed"}], source_log
        )
        if not ok:
            return {"ok": False, "error": err, "source_ref": entry.key, "result": None}
        return {"ok": True, "error": None, "source_ref": entry.key, "result": result}

    def get_token_supply(
        self, mint: str, source_log: SourceLog | None = None
    ) -> dict[str, Any]:
        """Call getTokenSupply for an SPL token mint."""
        ok, result, entry, err = self._call("getTokenSupply", [mint], source_log)
        if not ok:
            return {"ok": False, "error": err, "source_ref": entry.key, "result": None}
        return {"ok": True, "error": None, "source_ref": entry.key, "result": result}

    def get_slot(self, source_log: SourceLog | None = None) -> dict[str, Any]:
        """Call getSlot for chain context."""
        ok, result, entry, err = self._call("getSlot", [], source_log)
        if not ok:
            return {"ok": False, "error": err, "source_ref": entry.key, "result": None}
        return {"ok": True, "error": None, "source_ref": entry.key, "result": result}

    def inspect_mint(self, mint: str, source_log: SourceLog | None = None) -> RpcMintInfo:
        """Fetch getAccountInfo, getTokenSupply, and getSlot into a structured RpcMintInfo."""
        refs: list[str] = []
        acct = self.get_mint_info(mint, source_log=source_log)
        refs.append(acct["source_ref"])
        supply_res = self.get_token_supply(mint, source_log=source_log)
        refs.append(supply_res["source_ref"])
        slot_res = self.get_slot(source_log=source_log)
        refs.append(slot_res["source_ref"])

        slot_raw = slot_res.get("result")
        slot_val = slot_raw if isinstance(slot_raw, int) and not isinstance(slot_raw, bool) else None
        supply_ui = None
        if supply_res.get("ok") and isinstance(supply_res.get("result"), dict):
            val = supply_res["result"].get("value")
            if isinstance(val, dict):
                supply_ui = val.get("uiAmountString")

        if not acct.get("ok"):
            return RpcMintInfo(
                available=False,
                mint=mint,
                slot=slot_val,
                token_supply_ui=supply_ui,
                error=acct.get("error") or "RPC unavailable",
                source_refs=refs,
            )

        res_obj = acct.get("result")
        value = res_obj.get("value") if isinstance(res_obj, dict) else None
        return _build_rpc_mint_info(
            mint=mint,
            value=value,
            supply_ui=supply_ui,
            slot_val=slot_val,
            refs=refs,
            not_found_error="Mint account not found on Solana RPC",
        )


def parse_rpc_bundle_dict(mint: str, rpc_payload: dict[str, Any] | None) -> RpcMintInfo:
    """Parse pre-fetched/fixture RPC payload dict into RpcMintInfo."""
    if not isinstance(rpc_payload, dict) or not rpc_payload.get("available"):
        err = (
            (rpc_payload.get("error") if isinstance(rpc_payload, dict) else None)
            or "RPC unavailable"
        )
        return RpcMintInfo(available=False, mint=mint, error=err, source_refs=[])

    acct = rpc_payload.get("account_info")
    value = acct.get("value") if isinstance(acct, dict) else None
    supply_obj = rpc_payload.get("token_supply")
    supply_val = supply_obj.get("value") if isinstance(supply_obj, dict) else None
    supply_ui = supply_val.get("uiAmountString") if isinstance(supply_val, dict) else None
    slot = rpc_payload.get("slot")
    slot_val = slot if isinstance(slot, int) and not isinstance(slot, bool) else None
    refs_raw = rpc_payload.get("source_refs")
    refs = list(refs_raw) if isinstance(refs_raw, list) else []

    return _build_rpc_mint_info(
        mint=mint,
        value=value,
        supply_ui=supply_ui,
        slot_val=slot_val,
        refs=refs,
        not_found_error=rpc_payload.get("error") or "Mint account not found",
    )
