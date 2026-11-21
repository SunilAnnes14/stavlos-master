"""
Non-custodial lending service.

Users lend Circle USDC into established money markets (Aave v3 / Compound III) and
earn the market's supply interest. Stavlos prepares the unsigned transactions,
verifies what the user signed, and derives accrued interest from on-chain balances.
"""
import logging
import os

from pydantic import BaseModel

from src.lending.networks import ChainDeployment, get_deployment, get_network_mode, list_deployments
from src.lending.onchain import ChainReader, ChainReadError
from src.lending.plans import (
    ChainMeta,
    ExecutionPlan,
    LendingLedger,
    PlanStep,
    PlanStore,
    new_plan_id,
    now_iso,
)
from src.lending.transactions import (
    build_approve,
    build_deposit_for_burn,
    build_receive_message,
    build_supply,
    build_withdraw,
    from_base_units,
    normalize_address,
    to_base_units,
)
from src.storage.database import DatabaseManager

logger = logging.getLogger(__name__)


class PlanError(ValueError):
    """Raised for invalid plan requests or step submissions (maps to HTTP 400)."""


class LendingMarketInfo(BaseModel):
    chain: str
    chain_name: str
    chain_id: int
    protocol: str
    market_address: str
    asset: str = "USDC"
    asset_address: str
    supply_apr: float | None
    supply_apy: float | None
    utilization: float | None = None
    testnet: bool
    error: str | None = None


class LendingPosition(BaseModel):
    chain: str
    chain_name: str
    chain_id: int
    protocol: str
    supplied_balance: float  # principal + accrued interest, in USDC
    wallet_usdc_balance: float | None
    total_deposited: float  # through Stavlos
    total_withdrawn: float  # through Stavlos
    interest_earned: float | None  # lifetime; None if funds were supplied outside Stavlos
    supply_apy: float | None
    projected_annual_interest: float | None
    error: str | None = None


def _dashboard_url() -> str:
    return os.getenv("STAVLOS_DASHBOARD_URL", "http://localhost:3000").rstrip("/")


class LendingService:
    def __init__(self, db: DatabaseManager | None = None, reader: ChainReader | None = None):
        self.db = db or DatabaseManager()
        self.db.initialize_schema()
        self.reader = reader or ChainReader()
        self.plans = PlanStore(self.db)
        self.ledger = LendingLedger(self.db)

    # ─── Markets & positions ───

    def list_markets(self) -> list[LendingMarketInfo]:
        markets = []
        for dep in list_deployments():
            info = LendingMarketInfo(
                chain=dep.key,
                chain_name=dep.display_name,
                chain_id=dep.chain_id,
                protocol=dep.market.protocol,
                market_address=dep.market.address,
                asset_address=dep.usdc,
                supply_apr=None,
                supply_apy=None,
                testnet=dep.testnet,
            )
            try:
                rate = self.reader.read_market_rate(dep)
                info.supply_apr = round(rate.supply_apr, 4)
                info.supply_apy = round(rate.supply_apy, 4)
                info.utilization = round(rate.utilization, 4) if rate.utilization is not None else None
            except ChainReadError as e:
                info.error = str(e)
            markets.append(info)
        return markets

    def get_positions(self, wallet: str) -> list[LendingPosition]:
        wallet = normalize_address(wallet)
        positions = []
        for dep in list_deployments():
            deposited_u, withdrawn_u = self.ledger.totals_units(wallet, dep.chain_id)
            pos = LendingPosition(
                chain=dep.key,
                chain_name=dep.display_name,
                chain_id=dep.chain_id,
                protocol=dep.market.protocol,
                supplied_balance=0.0,
                wallet_usdc_balance=None,
                total_deposited=from_base_units(deposited_u, dep.usdc_decimals),
                total_withdrawn=from_base_units(withdrawn_u, dep.usdc_decimals),
                interest_earned=None,
                supply_apy=None,
                projected_annual_interest=None,
            )
            try:
                balance_u = self.reader.read_supplied_balance(dep, wallet)
                pos.supplied_balance = from_base_units(balance_u, dep.usdc_decimals)
                pos.wallet_usdc_balance = from_base_units(self.reader.read_usdc_balance(dep, wallet), dep.usdc_decimals)
                apy = self.reader.read_market_rate(dep).supply_apy
                pos.supply_apy = round(apy, 4)
                pos.projected_annual_interest = round(pos.supplied_balance * apy / 100, 6)
                # Lifetime interest = what's there now + what came out - what went in.
                # Only meaningful when every flow went through Stavlos (ledger covers it).
                lifetime_u = balance_u + withdrawn_u - deposited_u
                if deposited_u > 0 and lifetime_u >= 0:
                    pos.interest_earned = from_base_units(lifetime_u, dep.usdc_decimals)
            except ChainReadError as e:
                pos.error = str(e)
            positions.append(pos)
        return positions

    # ─── Plan builders ───

    def _new_plan(self, kind, wallet, summary, amount, source, destination, steps, simulation=None) -> ExecutionPlan:
        plan_id = new_plan_id()
        chains = {d.chain_id: ChainMeta.from_deployment(d) for d in (source, destination) if d is not None}
        steps[0].status = "ready"
        plan = ExecutionPlan(
            plan_id=plan_id,
            kind=kind,
            wallet=wallet,
            network_mode=get_network_mode(),
            status="awaiting_signature",
            summary=summary,
            amount=amount,
            source_chain=source.key if source else None,
            destination_chain=destination.key if destination else None,
            created_at=now_iso(),
            updated_at=now_iso(),
            signing_url=f"{_dashboard_url()}/?plan={plan_id}",
            chains=list(chains.values()),
            steps=steps,
            simulation=simulation,
        )
        self.plans.save(plan)
        return plan

    @staticmethod
    def _tx_step(index, action, title, description, dep: ChainDeployment, tx, amount_units=None) -> PlanStep:
        return PlanStep(
            index=index,
            kind="transaction",
            action=action,
            title=title,
            description=description,
            chain_id=dep.chain_id,
            chain_name=dep.display_name,
            tx=tx,
            amount_units=amount_units,
        )

    def _supply_steps(self, start: int, dep: ChainDeployment, wallet: str, units: int, amount: float) -> list[PlanStep]:
        proto = "Aave v3" if dep.market.protocol == "aave-v3" else "Compound III"
        return [
            self._tx_step(
                start, "approve", f"Approve {amount:,.2f} USDC for {proto}",
                f"Allows the {proto} market on {dep.display_name} to pull exactly {amount:,.2f} USDC from your wallet.",
                dep, build_approve(dep, dep.market.address, units),
            ),
            self._tx_step(
                start + 1, "supply", f"Lend {amount:,.2f} USDC on {proto}",
                f"Supplies USDC to {proto} on {dep.display_name}. Interest accrues every second at the market's live supply rate.",
                dep, build_supply(dep, wallet, units), amount_units=units,
            ),
        ]

    def plan_deposit(self, wallet: str, chain: str, amount: float) -> ExecutionPlan:
        wallet, dep, units = self._validate(wallet, chain, amount)
        steps = self._supply_steps(0, dep, wallet, units, amount)
        summary = f"Lend {amount:,.2f} USDC on {dep.display_name} ({dep.market.protocol})."
        return self._new_plan("deposit", wallet, summary, amount, dep, None, steps)

    def plan_withdraw(self, wallet: str, chain: str, amount: float | None = None) -> ExecutionPlan:
        wallet = self._wallet(wallet)
        dep = self._deployment(chain)
        units = None if amount is None else self._units(amount, dep)
        label = "entire balance (principal + interest)" if units is None else f"{amount:,.2f} USDC"
        steps = [
            self._tx_step(
                0, "withdraw", f"Withdraw {label}",
                f"Redeems {label} from {dep.market.protocol} on {dep.display_name} back to your wallet.",
                dep, build_withdraw(dep, wallet, units),
            )
        ]
        summary = f"Withdraw {label} from {dep.display_name} ({dep.market.protocol})."
        return self._new_plan("withdraw", wallet, summary, amount, dep, None, steps)

    def plan_rotation(
        self,
        wallet: str,
        source_chain: str,
        destination_chain: str,
        amount: float,
        withdraw_from_source_market: bool = False,
        deposit_on_destination: bool = True,
        simulation: dict | None = None,
    ) -> ExecutionPlan:
        wallet, src, units = self._validate(wallet, source_chain, amount)
        dst = self._deployment(destination_chain)
        if src.chain_id == dst.chain_id:
            raise PlanError("Source and destination chains must differ.")

        steps: list[PlanStep] = []
        if withdraw_from_source_market:
            steps.append(self._tx_step(
                0, "withdraw", f"Withdraw {amount:,.2f} USDC on {src.display_name}",
                f"Redeems USDC from {src.market.protocol} on {src.display_name} so it can be bridged.",
                src, build_withdraw(src, wallet, units),
            ))
        i = len(steps)
        steps.append(self._tx_step(
            i, "approve", f"Approve {amount:,.2f} USDC for Circle CCTP",
            "Allows Circle's TokenMessenger to burn exactly this amount of USDC on the source chain.",
            src, build_approve(src, src.token_messenger, units),
        ))
        steps.append(self._tx_step(
            i + 1, "burn", f"Bridge {amount:,.2f} USDC to {dst.display_name}",
            f"Burns USDC on {src.display_name}; Circle mints the same amount to your address on {dst.display_name}. "
            "Standard transfer: no bridge fee, waits for source-chain finality.",
            src, build_deposit_for_burn(src, dst, wallet, units),
        ))
        steps.append(PlanStep(
            index=i + 2, kind="attestation", action="attestation",
            title="Wait for Circle attestation",
            description="Circle signs the burn once the source chain finalizes (typically 13-20 minutes). No action needed.",
            chain_id=src.chain_id, chain_name=src.display_name,
        ))
        steps.append(PlanStep(
            index=i + 3, kind="transaction", action="mint",
            title=f"Receive USDC on {dst.display_name}",
            description="Submits Circle's attestation to mint your USDC on the destination chain.",
            chain_id=dst.chain_id, chain_name=dst.display_name,
        ))
        if deposit_on_destination:
            steps.extend(self._supply_steps(i + 4, dst, wallet, units, amount))

        summary = (
            f"Move {amount:,.2f} USDC from {src.display_name} to {dst.display_name} via Circle CCTP"
            + (f" and lend it on {dst.market.protocol}." if deposit_on_destination else ".")
        )
        return self._new_plan("rotation", wallet, summary, amount, src, dst, steps, simulation)

    # ─── Execution tracking ───

    def get_plan(self, plan_id: str, refresh: bool = True) -> ExecutionPlan:
        plan = self.plans.get(plan_id)
        if plan is None:
            raise PlanError(f"Plan {plan_id} not found.")
        if refresh and plan.status not in ("completed", "failed"):
            self._refresh(plan)
            self.plans.save(plan)
        return plan

    def submit_step(self, plan_id: str, step_index: int, tx_hash: str) -> ExecutionPlan:
        plan = self.get_plan(plan_id, refresh=False)
        if not (0 <= step_index < len(plan.steps)):
            raise PlanError("Step index out of range.")
        step = plan.steps[step_index]
        if step.kind != "transaction" or step.tx is None:
            raise PlanError("This step is not a signable transaction.")
        if step.status not in ("ready", "submitted", "failed"):
            raise PlanError(f"Step {step_index} is {step.status}; complete earlier steps first.")
        if not (isinstance(tx_hash, str) and tx_hash.startswith("0x") and len(tx_hash) == 66):
            raise PlanError("tx_hash must be a 0x-prefixed 32-byte hash.")

        step.tx_hash = tx_hash
        step.status = "submitted"
        step.detail = "Submitted; verifying on chain."
        if self._verify_step(plan, step) == "mismatch":
            # A hash that isn't this exact step, signed by this wallet, is rejected outright
            # and never persisted.
            raise PlanError(step.detail)
        self._advance(plan)
        self.plans.save(plan)
        return plan

    def _refresh(self, plan: ExecutionPlan) -> None:
        for step in plan.steps:
            if step.status == "submitted":
                self._verify_step(plan, step)
            elif step.kind == "attestation" and step.status == "ready":
                self._poll_attestation(plan, step)
            if step.status != "confirmed":
                break
        self._advance(plan)

    def _verify_step(self, plan: ExecutionPlan, step: PlanStep) -> str:
        """Checks a submitted step on chain and updates it. Returns the check status."""
        dep = get_deployment(str(step.chain_id), plan.network_mode)
        try:
            check = self.reader.check_transaction(dep, step.tx_hash, plan.wallet, step.tx.to, step.tx.data)
        except ChainReadError as e:
            step.detail = f"Could not verify yet: {e}"
            return "pending"
        if check.status == "pending":
            step.detail = check.detail
            return check.status
        if check.status == "mismatch":
            step.status = "failed"
            step.detail = f"Rejected: {check.detail}"
            return check.status
        if check.status == "failed":
            step.status = "failed"
            step.detail = "Transaction reverted. Adjust (e.g. balance, gas) and sign this step again."
            if step.action == "mint":
                step.detail += " If someone else already relayed this CCTP message, your USDC is already minted."
            return check.status

        step.status = "confirmed"
        step.detail = "Confirmed on chain."
        if step.action == "supply" and step.amount_units:
            self.ledger.record(plan.wallet, dep.chain_id, dep.market.protocol, "deposit", step.amount_units, step.tx_hash, plan.plan_id)
        elif step.action == "withdraw" and check.receipt is not None:
            received = self.reader.usdc_received(check.receipt, dep, plan.wallet)
            if received:
                self.ledger.record(plan.wallet, dep.chain_id, dep.market.protocol, "withdraw", received, step.tx_hash, plan.plan_id)
        return check.status

    def _poll_attestation(self, plan: ExecutionPlan, step: PlanStep) -> None:
        burn = next(s for s in plan.steps if s.action == "burn")
        src = get_deployment(str(burn.chain_id), plan.network_mode)
        dst = get_deployment(plan.destination_chain, plan.network_mode)
        try:
            att = self.reader.fetch_attestation(src, burn.tx_hash)
        except ChainReadError as e:
            step.detail = f"Attestation check failed, will retry: {e}"
            return
        if att.status != "complete":
            step.detail = "Waiting for source-chain finality and Circle's signature."
            return
        step.status = "confirmed"
        step.detail = "Circle attestation received."
        mint = plan.steps[step.index + 1]
        mint.tx = build_receive_message(dst, att.message, att.attestation)

    def _advance(self, plan: ExecutionPlan) -> None:
        """Unlocks the first unconfirmed step (once its inputs exist) and derives plan status."""
        for step in plan.steps:
            if step.status == "confirmed":
                continue
            if step.status == "blocked" and (step.kind == "attestation" or step.tx is not None):
                step.status = "ready"
            started = any(s.status in ("submitted", "confirmed", "failed") for s in plan.steps)
            plan.status = "in_progress" if started else "awaiting_signature"
            return
        plan.status = "completed"

    # ─── validation helpers ───

    @staticmethod
    def _wallet(wallet: str) -> str:
        try:
            return normalize_address(wallet)
        except ValueError as e:
            raise PlanError(str(e)) from e

    @staticmethod
    def _deployment(chain: str) -> ChainDeployment:
        try:
            return get_deployment(chain)
        except ValueError as e:
            raise PlanError(str(e)) from e

    @staticmethod
    def _units(amount: float, dep: ChainDeployment) -> int:
        try:
            return to_base_units(amount, dep.usdc_decimals)
        except (ValueError, ArithmeticError) as e:
            raise PlanError(f"Invalid amount: {e}") from e

    def _validate(self, wallet: str, chain: str, amount: float) -> tuple[str, ChainDeployment, int]:
        dep = self._deployment(chain)
        return self._wallet(wallet), dep, self._units(amount, dep)
