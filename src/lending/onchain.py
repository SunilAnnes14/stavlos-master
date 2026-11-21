"""
Read-only chain access over plain JSON-RPC, plus Circle's attestation (Iris) API.

Used to read live lending rates and balances, and to independently verify every
transaction hash a client reports, so the backend never trusts the browser's word
that a step happened.
"""
from dataclasses import dataclass
import logging
from typing import Any

import httpx
from eth_abi import decode, encode
from eth_utils import keccak

from src.lending.networks import IRIS_API_URL, ChainDeployment, get_network_mode

logger = logging.getLogger(__name__)

SECONDS_PER_YEAR = 31_536_000
_TRANSFER_TOPIC = "0x" + keccak(text="Transfer(address,address,uint256)").hex()


class ChainReadError(RuntimeError):
    pass


@dataclass
class MarketRate:
    supply_apr: float  # percent
    supply_apy: float  # percent, continuously compounded per second
    utilization: float | None = None  # 0..1, Compound only


@dataclass
class TxCheck:
    status: str  # "pending" | "confirmed" | "failed" | "mismatch"
    detail: str
    receipt: dict[str, Any] | None = None


@dataclass
class Attestation:
    status: str  # "pending" | "complete"
    message: str | None = None
    attestation: str | None = None


def _apr_to_apy(apr_fraction: float) -> float:
    return ((1 + apr_fraction / SECONDS_PER_YEAR) ** SECONDS_PER_YEAR - 1) * 100


class ChainReader:
    def __init__(self, timeout: float = 15.0):
        self._http = httpx.Client(timeout=timeout)

    # ─── transport ───

    def rpc(self, dep: ChainDeployment, method: str, params: list) -> Any:
        try:
            resp = self._http.post(
                dep.rpc_url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
            )
            resp.raise_for_status()
            body = resp.json()
        except (httpx.HTTPError, ValueError) as e:
            raise ChainReadError(f"{dep.display_name} RPC unreachable: {e}") from e
        if "error" in body:
            raise ChainReadError(f"{dep.display_name} RPC error: {body['error']}")
        return body.get("result")

    def eth_call(self, dep: ChainDeployment, to: str, signature: str, types: list[str] | None = None, args: list | None = None) -> bytes:
        data = "0x" + (keccak(text=signature)[:4] + encode(types or [], args or [])).hex()
        result = self.rpc(dep, "eth_call", [{"to": to, "data": data}, "latest"])
        if not isinstance(result, str) or not result.startswith("0x"):
            raise ChainReadError(f"Unexpected eth_call result from {dep.display_name}: {result!r}")
        return bytes.fromhex(result[2:])

    # ─── lending reads ───

    def read_market_rate(self, dep: ChainDeployment) -> MarketRate:
        market = dep.market
        if market.protocol == "aave-v3":
            raw = self.eth_call(dep, market.address, "getReserveData(address)", ["address"], [dep.usdc])
            # ReserveData is 15 static words; currentLiquidityRate (ray, APR) is word 2.
            words = decode(["uint256"] * 15, raw[: 32 * 15])
            apr = words[2] / 1e27
            return MarketRate(supply_apr=apr * 100, supply_apy=_apr_to_apy(apr))

        utilization = decode(["uint256"], self.eth_call(dep, market.address, "getUtilization()"))[0]
        per_second = decode(
            ["uint64"], self.eth_call(dep, market.address, "getSupplyRate(uint256)", ["uint256"], [utilization])
        )[0]
        apr = per_second * SECONDS_PER_YEAR / 1e18
        return MarketRate(supply_apr=apr * 100, supply_apy=_apr_to_apy(apr), utilization=utilization / 1e18)

    def read_supplied_balance(self, dep: ChainDeployment, wallet: str) -> int:
        """Supplied principal plus accrued interest, in USDC base units."""
        raw = self.eth_call(dep, dep.market.receipt_token, "balanceOf(address)", ["address"], [wallet])
        return decode(["uint256"], raw)[0]

    def read_usdc_balance(self, dep: ChainDeployment, wallet: str) -> int:
        return decode(["uint256"], self.eth_call(dep, dep.usdc, "balanceOf(address)", ["address"], [wallet]))[0]

    # ─── transaction verification ───

    def check_transaction(self, dep: ChainDeployment, tx_hash: str, expected_from: str, expected_to: str, expected_data: str) -> TxCheck:
        tx = self.rpc(dep, "eth_getTransactionByHash", [tx_hash])
        if tx is None:
            return TxCheck("pending", "Transaction not yet visible on chain.")
        if (tx.get("from") or "").lower() != expected_from.lower():
            return TxCheck("mismatch", "Transaction was not sent by the plan's wallet.")
        if (tx.get("to") or "").lower() != expected_to.lower():
            return TxCheck("mismatch", "Transaction targets a different contract than the plan step.")
        if (tx.get("input") or "").lower() != expected_data.lower():
            return TxCheck("mismatch", "Transaction calldata differs from the prepared step.")

        receipt = self.rpc(dep, "eth_getTransactionReceipt", [tx_hash])
        if receipt is None:
            return TxCheck("pending", "Transaction broadcast; waiting for inclusion.")
        if receipt.get("status") != "0x1":
            return TxCheck("failed", "Transaction reverted on chain.", receipt)
        return TxCheck("confirmed", "Confirmed on chain.", receipt)

    @staticmethod
    def usdc_received(receipt: dict[str, Any], dep: ChainDeployment, wallet: str) -> int:
        """Sum of USDC Transfer logs into `wallet` within a receipt."""
        wallet_topic = "0x" + wallet.lower().removeprefix("0x").rjust(64, "0")
        total = 0
        for log in receipt.get("logs", []):
            topics = [t.lower() for t in log.get("topics", [])]
            if (
                (log.get("address") or "").lower() == dep.usdc.lower()
                and len(topics) == 3
                and topics[0] == _TRANSFER_TOPIC
                and topics[2] == wallet_topic
            ):
                total += int(log.get("data", "0x0"), 16)
        return total

    # ─── Circle attestation ───

    def fetch_attestation(self, source: ChainDeployment, burn_tx_hash: str) -> Attestation:
        url = f"{IRIS_API_URL[get_network_mode()]}/v2/messages/{source.cctp_domain}"
        try:
            resp = self._http.get(url, params={"transactionHash": burn_tx_hash})
        except httpx.HTTPError as e:
            raise ChainReadError(f"Circle attestation API unreachable: {e}") from e
        if resp.status_code == 404:
            return Attestation("pending")
        if resp.status_code >= 400:
            raise ChainReadError(f"Circle attestation API error {resp.status_code}: {resp.text[:200]}")
        messages = resp.json().get("messages") or []
        if not messages:
            return Attestation("pending")
        msg = messages[0]
        attestation = msg.get("attestation")
        if msg.get("status") != "complete" or not attestation or attestation == "PENDING":
            return Attestation("pending")
        return Attestation("complete", message=msg.get("message"), attestation=attestation)
