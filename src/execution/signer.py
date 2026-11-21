"""
SIGNER BOUNDARY. The only module that ever touches a private key.

* Imported only by src/execution/chain.py (the gated live executor). A static test
  (tests/test_safety_boundaries.py) fails if agents, copilot, API, MCP or advisor code
  imports it.
* The key is read from STAVLOS_LIVE_PRIVATE_KEY at construction, never logged and never
  returned. It signs only transactions that already passed TxGuard.
* Needs the optional `eth-account` package; without it live signing is unavailable.
"""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from typing import Any

from src.blockchain.adapter import NotConfiguredError


class Signer(ABC):
    address: str

    @abstractmethod
    def sign_transaction(self, tx: dict[str, Any]) -> str:
        """Returns a raw signed transaction as 0x-hex."""


class EnvKeySigner(Signer):
    def __init__(self) -> None:
        key = os.getenv("STAVLOS_LIVE_PRIVATE_KEY", "").strip()
        if not key:
            raise NotConfiguredError("STAVLOS_LIVE_PRIVATE_KEY not set")
        try:
            from eth_account import Account  # optional dependency
        except ImportError as e:
            raise NotConfiguredError("live signing requires `pip install eth-account`") from e
        self._account = Account.from_key(key)
        self.address = self._account.address
        del key

    def sign_transaction(self, tx: dict[str, Any]) -> str:
        signed = self._account.sign_transaction(tx)
        raw = getattr(signed, "raw_transaction", None) or getattr(signed, "rawTransaction")
        return "0x" + bytes(raw).hex()

    def __repr__(self) -> str:  # never leak key material
        return f"EnvKeySigner(address={self.address})"
