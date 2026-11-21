"""
Tests for non-custodial lending: calldata encoding, plan ordering, on-chain verification
of user-signed steps, CCTP attestation handoff, and interest accounting. RPC is faked.
"""
import pytest
from eth_utils import keccak

from src.lending.networks import get_deployment
from src.lending.onchain import Attestation, ChainReader, MarketRate, TxCheck
from src.lending.service import LendingService, PlanError
from src.lending.transactions import build_supply, to_base_units
from src.storage.database import DatabaseManager

WALLET = "0xd8dA6BF26964aF9D7eEd9e03E53415D37aA96045"
OTHER = "0x000000000000000000000000000000000000dEaD"


class FakeReader(ChainReader):
    def __init__(self):
        self.txs: dict[str, dict] = {}  # hash -> {"from","to","input","status","logs"}
        self.balance = 0
        self.attestation = Attestation("pending")

    def read_market_rate(self, dep):
        return MarketRate(supply_apr=4.0, supply_apy=4.08)

    def read_supplied_balance(self, dep, wallet):
        return self.balance

    def read_usdc_balance(self, dep, wallet):
        return 0

    def check_transaction(self, dep, tx_hash, expected_from, expected_to, expected_data):
        tx = self.txs.get(tx_hash)
        if tx is None:
            return TxCheck("pending", "not seen")
        if tx["from"].lower() != expected_from.lower() or tx["input"] != expected_data:
            return TxCheck("mismatch", "Transaction was not sent by the plan's wallet.")
        if tx.get("status") == "pending":
            return TxCheck("pending", "waiting")
        receipt = {"status": "0x1" if tx.get("status", "ok") == "ok" else "0x0", "logs": tx.get("logs", [])}
        return TxCheck("confirmed" if receipt["status"] == "0x1" else "failed", "", receipt)

    def fetch_attestation(self, source, burn_tx_hash):
        return self.attestation


def _hash(n: int) -> str:
    return "0x" + f"{n:064x}"


@pytest.fixture
def svc(monkeypatch):
    monkeypatch.setenv("STAVLOS_NETWORK_MODE", "testnet")
    return LendingService(DatabaseManager(":memory:"), FakeReader())


def _sign(svc, plan, idx, n, sender=WALLET, **kw):
    step = plan.steps[idx]
    svc.reader.txs[_hash(n)] = {"from": sender, "to": step.tx.to, "input": step.tx.data, **kw}
    return svc.submit_step(plan.plan_id, idx, _hash(n))


def test_supply_calldata_selectors():
    arb, eth = get_deployment("Arbitrum", "testnet"), get_deployment("Ethereum", "testnet")
    assert build_supply(arb, WALLET, 1).data.startswith("0x" + keccak(text="supply(address,uint256,address,uint16)")[:4].hex())
    assert build_supply(eth, WALLET, 1).data.startswith("0x" + keccak(text="supply(address,uint256)")[:4].hex())
    assert to_base_units("12.3456789") == 12_345_678


def test_deposit_plan_requires_ordered_verified_signatures(svc):
    plan = svc.plan_deposit(WALLET, "Arbitrum", 100)
    assert [s.action for s in plan.steps] == ["approve", "supply"]
    assert [s.status for s in plan.steps] == ["ready", "blocked"]
    with pytest.raises(PlanError):  # cannot skip ahead
        svc.submit_step(plan.plan_id, 1, _hash(9))

    plan = _sign(svc, plan, 0, 1)
    assert plan.steps[0].status == "confirmed" and plan.steps[1].status == "ready"
    plan = _sign(svc, plan, 1, 2)
    assert plan.status == "completed"

    svc.reader.balance = to_base_units(100.5)
    pos = next(p for p in svc.get_positions(WALLET) if p.chain == "Arbitrum")
    assert pos.total_deposited == 100.0
    assert pos.interest_earned == pytest.approx(0.5)
    assert pos.projected_annual_interest == pytest.approx(100.5 * 0.0408)


def test_hash_from_another_wallet_is_rejected(svc):
    plan = svc.plan_deposit(WALLET, "Base", 10)
    with pytest.raises(PlanError):
        _sign(svc, plan, 0, 3, sender=OTHER)
    assert svc.get_plan(plan.plan_id, refresh=False).steps[0].status == "ready"


def test_reverted_step_can_be_resigned(svc):
    plan = svc.plan_deposit(WALLET, "Base", 10)
    plan = _sign(svc, plan, 0, 4, status="reverted")
    assert plan.steps[0].status == "failed"
    plan = _sign(svc, plan, 0, 5)
    assert plan.steps[0].status == "confirmed"


def test_rotation_waits_for_attestation_then_builds_mint(svc):
    plan = svc.plan_rotation(WALLET, "Ethereum", "Arbitrum", 50)
    assert [s.action for s in plan.steps] == ["approve", "burn", "attestation", "mint", "approve", "supply"]
    plan = _sign(svc, plan, 0, 10)
    plan = _sign(svc, plan, 1, 11)
    assert plan.steps[2].status == "ready" and plan.steps[3].tx is None

    assert svc.get_plan(plan.plan_id).steps[2].status == "ready"  # still pending at Circle
    svc.reader.attestation = Attestation("complete", message="0x" + "ab" * 40, attestation="0x" + "cd" * 65)
    plan = svc.get_plan(plan.plan_id)
    assert plan.steps[2].status == "confirmed"
    assert plan.steps[3].status == "ready" and plan.steps[3].tx.chain_id == 421614


def test_invalid_requests(svc):
    with pytest.raises(PlanError):
        svc.plan_deposit("0x123", "Arbitrum", 10)
    with pytest.raises(PlanError):
        svc.plan_deposit(WALLET, "Solana", 10)
    with pytest.raises(PlanError):
        svc.plan_rotation(WALLET, "Base", "Base", 10)
    with pytest.raises(PlanError):
        svc.plan_deposit(WALLET, "Base", 0)
