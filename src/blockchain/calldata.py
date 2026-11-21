"""
Router calldata encode/decode for supported ABI *profiles*.

Only one profile exists: "uniswap_v2" (swapExactTokensForTokens / getAmountsOut). Stavlos
does NOT claim HSKSwap uses it. The operator must verify that against HSKSwap's own docs
and opt in via HSKSWAP_ROUTER_ABI_PROFILE. Decoding exists so the pre-sign TxGuard can check
that the bytes about to be signed say what we intended (amount, min-out, recipient, deadline).
"""
from __future__ import annotations

from dataclasses import dataclass

from eth_abi import decode, encode
from eth_utils import keccak

SUPPORTED_PROFILES = {"uniswap_v2"}

SWAP_SIG = "swapExactTokensForTokens(uint256,uint256,address[],address,uint256)"
SWAP_TYPES = ["uint256", "uint256", "address[]", "address", "uint256"]
GET_AMOUNTS_OUT_SIG = "getAmountsOut(uint256,address[])"
APPROVE_SIG = "approve(address,uint256)"


def selector(sig: str) -> bytes:
    return keccak(text=sig)[:4]


@dataclass(frozen=True)
class DecodedSwap:
    amount_in: int
    amount_out_min: int
    path: tuple[str, ...]
    to: str
    deadline: int


def encode_swap(amount_in: int, amount_out_min: int, path: list[str], to: str, deadline: int) -> str:
    body = encode(SWAP_TYPES, [amount_in, amount_out_min, path, to, deadline])
    return "0x" + (selector(SWAP_SIG) + body).hex()


def decode_swap(data_hex: str) -> DecodedSwap:
    raw = bytes.fromhex(data_hex[2:] if data_hex.startswith("0x") else data_hex)
    if raw[:4] != selector(SWAP_SIG):
        raise ValueError("calldata is not swapExactTokensForTokens")
    a_in, a_min, path, to, deadline = decode(SWAP_TYPES, raw[4:])
    return DecodedSwap(a_in, a_min, tuple(p.lower() for p in path), to.lower(), deadline)


def encode_get_amounts_out(amount_in: int, path: list[str]) -> str:
    return "0x" + (selector(GET_AMOUNTS_OUT_SIG) + encode(["uint256", "address[]"], [amount_in, path])).hex()
