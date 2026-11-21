"""
Execution plans: ordered, unsigned transaction steps that only the user can sign.

A plan is persisted in SQLite so that every process (REST API, MCP server) sees the
same state. Steps unlock strictly in order, and a step is only marked confirmed after
the backend has independently verified the reported transaction on chain.
"""
from datetime import datetime, timezone
import json
from typing import Literal
import uuid

from pydantic import BaseModel

from src.lending.networks import ChainDeployment
from src.lending.transactions import UnsignedTx
from src.storage.database import DatabaseManager

StepKind = Literal["transaction", "attestation"]
StepAction = Literal["approve", "supply", "withdraw", "burn", "attestation", "mint"]
StepStatus = Literal["blocked", "ready", "submitted", "confirmed", "failed"]
PlanKind = Literal["deposit", "withdraw", "rotation"]
PlanStatus = Literal["awaiting_signature", "in_progress", "completed", "failed"]


class ChainMeta(BaseModel):
    chain_id: int
    name: str
    rpc_url: str
    explorer_url: str
    native_symbol: str

    @classmethod
    def from_deployment(cls, dep: ChainDeployment) -> "ChainMeta":
        return cls(
            chain_id=dep.chain_id,
            name=dep.display_name,
            rpc_url=dep.rpc_url,
            explorer_url=dep.explorer_url,
            native_symbol=dep.native_symbol,
        )


class PlanStep(BaseModel):
    index: int
    kind: StepKind
    action: StepAction
    title: str
    description: str
    chain_id: int
    chain_name: str
    tx: UnsignedTx | None = None
    status: StepStatus = "blocked"
    tx_hash: str | None = None
    detail: str | None = None
    # Exact deposit size for supply steps, used for principal/interest accounting.
    amount_units: int | None = None


class ExecutionPlan(BaseModel):
    plan_id: str
    kind: PlanKind
    wallet: str
    network_mode: str
    status: PlanStatus
    summary: str
    amount: float | None
    source_chain: str | None
    destination_chain: str | None
    created_at: str
    updated_at: str
    signing_url: str
    chains: list[ChainMeta]
    steps: list[PlanStep]
    simulation: dict | None = None
    consent_notice: str = (
        "Nothing moves until you sign each step in your own wallet. "
        "Stavlos and its AI agents never hold your keys and cannot sign on your behalf."
    )

    def current_step(self) -> PlanStep | None:
        return next((s for s in self.steps if s.status != "confirmed"), None)


def new_plan_id() -> str:
    return f"plan_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class PlanStore:
    def __init__(self, db: DatabaseManager):
        self.db = db

    def save(self, plan: ExecutionPlan) -> None:
        plan.updated_at = now_iso()
        with self.db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO execution_plans (plan_id, kind, wallet, status, network_mode, created_at, updated_at, plan_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(plan_id) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    plan_json = excluded.plan_json
                """,
                (
                    plan.plan_id,
                    plan.kind,
                    plan.wallet.lower(),
                    plan.status,
                    plan.network_mode,
                    plan.created_at,
                    plan.updated_at,
                    plan.model_dump_json(),
                ),
            )
            conn.commit()

    def get(self, plan_id: str) -> ExecutionPlan | None:
        with self.db.get_connection() as conn:
            row = conn.execute("SELECT plan_json FROM execution_plans WHERE plan_id = ?", (plan_id,)).fetchone()
        return ExecutionPlan.model_validate(json.loads(row["plan_json"])) if row else None

    def list_for_wallet(self, wallet: str, limit: int = 20) -> list[ExecutionPlan]:
        with self.db.get_connection() as conn:
            rows = conn.execute(
                "SELECT plan_json FROM execution_plans WHERE wallet = ? ORDER BY created_at DESC LIMIT ?",
                (wallet.lower(), limit),
            ).fetchall()
        return [ExecutionPlan.model_validate(json.loads(r["plan_json"])) for r in rows]


class LendingLedger:
    """Tracks principal supplied/withdrawn through Stavlos so accrued interest can be derived."""

    def __init__(self, db: DatabaseManager):
        self.db = db

    def record(self, wallet: str, chain_id: int, protocol: str, direction: str, amount_units: int, tx_hash: str, plan_id: str) -> None:
        with self.db.get_connection() as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO lending_ledger
                    (wallet, chain_id, protocol, direction, amount_units, tx_hash, plan_id, recorded_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (wallet.lower(), chain_id, protocol, direction, amount_units, tx_hash.lower(), plan_id, now_iso()),
            )
            conn.commit()

    def totals_units(self, wallet: str, chain_id: int) -> tuple[int, int]:
        """Returns (total deposited, total withdrawn) in base units."""
        with self.db.get_connection() as conn:
            row = conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN direction = 'deposit' THEN amount_units ELSE 0 END), 0) AS deposited,
                    COALESCE(SUM(CASE WHEN direction = 'withdraw' THEN amount_units ELSE 0 END), 0) AS withdrawn
                FROM lending_ledger WHERE wallet = ? AND chain_id = ?
                """,
                (wallet.lower(), chain_id),
            ).fetchone()
        return int(row["deposited"]), int(row["withdrawn"])
