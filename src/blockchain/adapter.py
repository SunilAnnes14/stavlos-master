"""
DexAdapter interface. Every venue (simulated, replay, HSKSwap) implements it.

`get_pools()` returns RAW records: untrusted dicts. `src.trading.snapshot.SnapshotBuilder`
is the validation boundary, and downstream code consumes only validated snapshots.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from src.blockchain.models import Quote, Route, SwapReceipt, SwapRequest, SwapSimulation


class DexError(Exception):
    """Base error for adapter failures."""


class RpcError(DexError):
    """Transport / node failure."""


class NotConfiguredError(DexError):
    """A required chain-specific value (address, RPC, ABI profile) is missing."""


class QuoteError(DexError):
    """No executable quote (unknown pool, zero liquidity, ...)."""


class SwapRevertedError(DexError):
    """Transaction reverted on chain."""


class InsufficientAllowanceError(DexError):
    pass


class InsufficientBalanceError(DexError):
    pass


class ReceiptTimeoutError(DexError):
    """Receipt not available within the bounded wait."""


class GasPriceTooHighError(DexError):
    pass


class DexAdapter(ABC):
    name: str = "abstract"
    #: True only for adapters that broadcast to a real network.
    is_live: bool = False

    @abstractmethod
    def get_pools(self) -> list[dict[str, Any]]:
        """Raw, unvalidated pool records."""

    @abstractmethod
    def get_quote(self, route: Route, amount_in: float) -> Quote:
        """Fresh executable quote from current venue state."""

    @abstractmethod
    def simulate_swap(self, request: SwapRequest) -> SwapSimulation:
        """Dry run: would this request succeed right now, and for how much?"""

    @abstractmethod
    def submit_swap(self, request: SwapRequest, signed_tx: Any = None) -> str:
        """Broadcast a swap and return its tx hash. Live path only (or the simulated chain in tests)."""

    @abstractmethod
    def get_receipt(self, tx_hash: str) -> SwapReceipt | None:
        """Receipt, or None while pending."""

    @abstractmethod
    def get_balance(self, owner: str, token: str) -> float: ...

    @abstractmethod
    def get_allowance(self, owner: str, token: str, spender: str) -> float: ...

    @abstractmethod
    def gas_price_gwei(self) -> float: ...
