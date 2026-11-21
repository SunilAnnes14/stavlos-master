"""
TxGuard: pre-sign verification. The bytes about to be signed are DECODED and compared to
what the approved trade intended. Any mismatch means no signature.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from src.blockchain.calldata import decode_swap


@dataclass
class TxExpectation:
    router: str
    chain_id: int
    recipient: str
    path: list[str]                 # token addresses, in order
    amount_in_units: int
    min_amount_out_units: int
    max_amount_in_units: int        # hard live cap in base units
    max_gas_price_wei: int
    now: datetime
    max_deadline_seconds: int = 300


def verify_swap_tx(tx: dict, exp: TxExpectation) -> list[str]:
    """Returns a list of problems; empty means OK to sign."""
    errs: list[str] = []
    if str(tx.get("to", "")).lower() != exp.router.lower():
        errs.append("tx.to is not the allowlisted router")
    if int(tx.get("chainId", -1)) != exp.chain_id:
        errs.append("chainId mismatch")
    if int(tx.get("value", 0)) != 0:
        errs.append("native value must be 0 for token swaps")
    gp = int(tx.get("gasPrice", tx.get("maxFeePerGas", 0)))
    if gp <= 0 or gp > exp.max_gas_price_wei:
        errs.append("gas price missing or above ceiling")
    try:
        d = decode_swap(tx.get("data", ""))
    except Exception as e:
        return errs + [f"calldata does not decode as an allowed swap: {e}"]
    if d.amount_in != exp.amount_in_units:
        errs.append("calldata amountIn differs from the approved size")
    if d.amount_in > exp.max_amount_in_units:
        errs.append("amountIn above live per-trade cap")
    if d.amount_out_min <= 0:
        errs.append("amountOutMin must be > 0 (no unprotected swaps)")
    if d.amount_out_min < exp.min_amount_out_units:
        errs.append("amountOutMin below the validated minimum")
    if d.to != exp.recipient.lower():
        errs.append("recipient is not our own wallet")
    if list(d.path) != [p.lower() for p in exp.path]:
        errs.append("swap path differs from the approved route")
    now_ts = int(exp.now.timestamp())
    if not (now_ts < d.deadline <= now_ts + exp.max_deadline_seconds):
        errs.append("deadline missing, expired, or too far in the future")
    return errs
