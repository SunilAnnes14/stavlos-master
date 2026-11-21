"""
HskSwapAdapter: real JSON-RPC adapter for HSKSwap on HSK Chain. PLACEHOLDERS ONLY.

Stavlos ships NO HSKSwap facts: no chain ID, RPC URL, router/factory/token addresses, fee
tiers or ABI. Every value comes from env (see .env.example) and must be filled in from
official HSKSwap / HashKey Chain documentation. Until then every method raises
NotConfiguredError, and paper mode never touches this adapter.

The only supported router ABI profile is "uniswap_v2". Set it ONLY after verifying that the
HSKSwap router actually matches. Pool reads assume Uniswap-V2-style pair contracts
(token0/token1/getReserves), under the same caveat.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx
from eth_abi import decode, encode

from src.blockchain.adapter import DexAdapter, NotConfiguredError, QuoteError, RpcError
from src.blockchain.calldata import SUPPORTED_PROFILES, encode_get_amounts_out, encode_swap, selector
from src.blockchain.models import Quote, Route, SwapReceipt, SwapRequest, SwapSimulation

TRANSFER_TOPIC = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"


@dataclass
class HskSwapConfig:
    rpc_url: str = ""
    chain_id: int | None = None
    router: str = ""
    factory: str = ""
    abi_profile: str = ""
    tokens: dict[str, str] = field(default_factory=dict)       # SYMBOL -> address
    decimals: dict[str, int] = field(default_factory=dict)     # SYMBOL -> decimals (read on demand)
    pool_addresses: list[str] = field(default_factory=list)
    fee_bps: int | None = None                                  # must be verified per HSKSwap docs
    max_gas_price_gwei: float | None = None
    gas_units_per_hop: int = 150_000
    native_usd_price: float | None = None                       # operator-supplied for gas USD estimate

    @classmethod
    def from_env(cls) -> "HskSwapConfig":
        def _tokens(raw: str) -> dict[str, str]:
            out = {}
            for part in filter(None, (p.strip() for p in raw.split(","))):
                sym, _, addr = part.partition("=")
                out[sym.strip().upper()] = addr.strip()
            return out

        def _num(name: str, typ: type) -> Any:
            v = os.getenv(name, "").strip()
            return typ(v) if v else None

        return cls(
            rpc_url=os.getenv("HSK_RPC_URL", "").strip(),
            chain_id=_num("HSK_CHAIN_ID", int),
            router=os.getenv("HSKSWAP_ROUTER_ADDRESS", "").strip(),
            factory=os.getenv("HSKSWAP_FACTORY_ADDRESS", "").strip(),
            abi_profile=os.getenv("HSKSWAP_ROUTER_ABI_PROFILE", "").strip(),
            tokens=_tokens(os.getenv("HSK_TOKEN_ADDRESSES", "")),
            pool_addresses=[a.strip() for a in os.getenv("HSKSWAP_POOL_ADDRESSES", "").split(",") if a.strip()],
            fee_bps=_num("HSKSWAP_FEE_BPS", int),
            max_gas_price_gwei=_num("HSK_MAX_GAS_PRICE_GWEI", float),
            native_usd_price=_num("HSK_NATIVE_USD_PRICE", float),
        )

    def missing(self) -> list[str]:
        miss = []
        if not self.rpc_url:
            miss.append("HSK_RPC_URL")
        if self.chain_id is None:
            miss.append("HSK_CHAIN_ID")
        if not self.router:
            miss.append("HSKSWAP_ROUTER_ADDRESS")
        if self.abi_profile not in SUPPORTED_PROFILES:
            miss.append("HSKSWAP_ROUTER_ABI_PROFILE (verified)")
        if not self.tokens:
            miss.append("HSK_TOKEN_ADDRESSES")
        if self.fee_bps is None:
            miss.append("HSKSWAP_FEE_BPS")
        if self.max_gas_price_gwei is None:
            miss.append("HSK_MAX_GAS_PRICE_GWEI")
        return miss


class HskSwapAdapter(DexAdapter):
    name = "hskswap"
    is_live = True

    def __init__(self, config: HskSwapConfig | None = None, http: httpx.Client | None = None):
        self.config = config or HskSwapConfig.from_env()
        self._http = http
        self._rpc_id = 0

    def _require(self) -> None:
        miss = self.config.missing()
        if miss:
            raise NotConfiguredError("HSKSwap adapter not configured; missing: " + ", ".join(miss))

    # ── JSON-RPC ──
    def rpc(self, method: str, params: list) -> Any:
        self._require()
        self._rpc_id += 1
        client = self._http or httpx.Client(timeout=15.0)
        try:
            r = client.post(self.config.rpc_url, json={"jsonrpc": "2.0", "id": self._rpc_id, "method": method, "params": params})
            r.raise_for_status()
            body = r.json()
        except (httpx.HTTPError, ValueError) as e:
            raise RpcError(f"{method}: {e}") from e
        finally:
            if self._http is None:
                client.close()
        if "error" in body:
            raise RpcError(f"{method}: {body['error']}")
        return body.get("result")

    def _call(self, to: str, data: str) -> bytes:
        res = self.rpc("eth_call", [{"to": to, "data": data}, "latest"])
        return bytes.fromhex(res[2:]) if isinstance(res, str) and res.startswith("0x") else b""

    def _addr(self, symbol: str) -> str:
        if symbol not in self.config.tokens:
            raise QuoteError(f"token {symbol} not in HSK_TOKEN_ADDRESSES allowlist")
        return self.config.tokens[symbol]

    def _symbol(self, address: str) -> str | None:
        for s, a in self.config.tokens.items():
            if a.lower() == address.lower():
                return s
        return None

    def decimals_of(self, symbol: str) -> int:
        if symbol not in self.config.decimals:
            out = self._call(self._addr(symbol), "0x" + selector("decimals()").hex())
            self.config.decimals[symbol] = decode(["uint8"], out)[0]
        return self.config.decimals[symbol]

    def to_units(self, symbol: str, amount: float) -> int:
        return int(round(amount * 10 ** self.decimals_of(symbol)))

    def from_units(self, symbol: str, units: int) -> float:
        return units / 10 ** self.decimals_of(symbol)

    # ── DexAdapter ──
    def get_pools(self) -> list[dict[str, Any]]:
        self._require()
        now = datetime.now(timezone.utc).isoformat()
        block = int(self.rpc("eth_blockNumber", []), 16)
        out = []
        for pair in self.config.pool_addresses:
            t0 = decode(["address"], self._call(pair, "0x" + selector("token0()").hex()))[0]
            t1 = decode(["address"], self._call(pair, "0x" + selector("token1()").hex()))[0]
            r0, r1, _ = decode(["uint112", "uint112", "uint32"], self._call(pair, "0x" + selector("getReserves()").hex()))
            s0, s1 = self._symbol(t0), self._symbol(t1)
            if not s0 or not s1:
                continue  # never trade a token outside the allowlist
            out.append({
                "pool_id": pair.lower(), "dex": "hskswap", "token0": s0, "token1": s1,
                "reserve0": self.from_units(s0, r0), "reserve1": self.from_units(s1, r1),
                "fee_bps": self.config.fee_bps, "observed_at": now, "block_number": block,
            })
        return out

    def _gas_usd(self, hops: int) -> float:
        if self.config.native_usd_price is None:
            raise NotConfiguredError("HSK_NATIVE_USD_PRICE needed to price gas in USD")
        gwei = self.gas_price_gwei()
        return hops * self.config.gas_units_per_hop * gwei * 1e-9 * self.config.native_usd_price

    def get_quote(self, route: Route, amount_in: float) -> Quote:
        self._require()
        path = [self._addr(route.token_in)] + [self._addr(h.token_out) for h in route.hops]
        units_in = self.to_units(route.token_in, amount_in)
        out = self._call(self.config.router, encode_get_amounts_out(units_in, path))
        amounts = decode(["uint256[]"], out)[0]
        amount_out = self.from_units(route.token_out, amounts[-1])
        # The router quote already includes fees and impact. The fee/impact split is not
        # observable from getAmountsOut, so no_fee/mid are estimated from the configured fee.
        fee_factor = (1 - (self.config.fee_bps or 0) / 10_000) ** len(route.hops)
        no_fee = amount_out / fee_factor if fee_factor > 0 else amount_out
        return Quote(
            route=route, amount_in=amount_in, amount_out=amount_out, amount_out_no_fee=no_fee,
            amount_out_mid=no_fee, price_impact_bps=0.0, gas_cost_usd=self._gas_usd(len(route.hops)),
            quoted_at=datetime.now(timezone.utc), source=self.name,
        )

    def simulate_swap(self, request: SwapRequest) -> SwapSimulation:
        try:
            q = self.get_quote(request.route, request.amount_in)
        except (QuoteError, RpcError) as e:
            return SwapSimulation(ok=False, reason=str(e))
        if q.amount_out < request.min_amount_out:
            return SwapSimulation(ok=False, quote=q, reason="output below min_amount_out")
        return SwapSimulation(ok=True, quote=q)

    def build_swap_tx(self, request: SwapRequest, wallet: str, gas_price_gwei: float) -> dict[str, Any]:
        """Unsigned swap tx for the (operator-verified) uniswap_v2 router profile. TxGuard checks it before signing."""
        self._require()
        path = [self._addr(request.route.token_in)] + [self._addr(h.token_out) for h in request.route.hops]
        data = encode_swap(self.to_units(request.route.token_in, request.amount_in),
                           self.to_units(request.route.token_out, request.min_amount_out),
                           path, wallet, int(request.deadline.timestamp()))
        nonce = int(self.rpc("eth_getTransactionCount", [wallet, "pending"]), 16)
        return {"to": self.config.router, "data": data, "value": 0, "chainId": self.config.chain_id, "nonce": nonce,
                "gas": self.config.gas_units_per_hop * len(request.route.hops) + 50_000,
                "gasPrice": int(gas_price_gwei * 1e9)}

    def submit_swap(self, request: SwapRequest, signed_tx: Any = None) -> str:
        self._require()
        if not signed_tx:
            raise NotConfiguredError("submit_swap needs a signed raw transaction from the signer boundary")
        return self.rpc("eth_sendRawTransaction", [signed_tx])

    def get_receipt(self, tx_hash: str) -> SwapReceipt | None:
        rec = self.rpc("eth_getTransactionReceipt", [tx_hash])
        if rec is None:
            return None
        ok = int(rec.get("status", "0x0"), 16) == 1
        gas_used = int(rec.get("gasUsed", "0x0"), 16)
        eff_price = int(rec.get("effectiveGasPrice", "0x0"), 16)
        gas_usd = gas_used * eff_price * 1e-18 * (self.config.native_usd_price or 0.0)
        # Amounts are reconstructed from ERC-20 Transfer logs; the executor ALSO checks balances.
        moved: dict[str, float] = {}
        frm = rec.get("from", "").lower()
        for log in rec.get("logs", []):
            topics = log.get("topics", [])
            sym = self._symbol(log.get("address", ""))
            if not sym or len(topics) != 3 or topics[0].lower() != TRANSFER_TOPIC:
                continue
            src = "0x" + topics[1][-40:]
            dst = "0x" + topics[2][-40:]
            val = self.from_units(sym, int(log.get("data", "0x0"), 16))
            if src.lower() == frm:
                moved[sym] = moved.get(sym, 0.0) - val
            if dst.lower() == frm:
                moved[sym] = moved.get(sym, 0.0) + val
        spent = [(s, -v) for s, v in moved.items() if v < 0]
        got = [(s, v) for s, v in moved.items() if v > 0]
        return SwapReceipt(
            tx_hash=tx_hash, status="success" if ok else "reverted", client_order_id="",
            amount_in=spent[0][1] if spent else 0.0, amount_out=got[0][1] if got else 0.0,
            token_in=spent[0][0] if spent else "", token_out=got[0][0] if got else "",
            gas_cost_usd=gas_usd, block_number=int(rec.get("blockNumber", "0x0"), 16),
            timestamp=datetime.now(timezone.utc),
        )

    def get_balance(self, owner: str, token: str) -> float:
        data = "0x" + (selector("balanceOf(address)") + encode(["address"], [owner])).hex()
        return self.from_units(token, decode(["uint256"], self._call(self._addr(token), data))[0])

    def get_allowance(self, owner: str, token: str, spender: str) -> float:
        data = "0x" + (selector("allowance(address,address)") + encode(["address", "address"], [owner, spender])).hex()
        return self.from_units(token, decode(["uint256"], self._call(self._addr(token), data))[0])

    def gas_price_gwei(self) -> float:
        return int(self.rpc("eth_gasPrice", []), 16) / 1e9
