# Cross-Chain Stablecoin Yield Optimizer — System Architecture & Specification

> **v2 status (hackathon/ai-trading):** this document describes the v1 yield optimizer, and §1–§6 are kept as the v1 record. v2 adds a trading stack (DEX adapters, scanners, committee, deterministic Risk Guardian, Emergency Guardian, paper/live execution, Trade Passports). **v2 is not "zero execution":** it contains a gated, paper-by-default execution path. See §7 below.

## 1. Executive Summary & Design Philosophy
The **Cross-Chain Stablecoin Yield Optimizer** is an institutional-grade, simulation-only analytics platform designed to evaluate, rank, and simulate yield strategies across decentralized finance (DeFi) protocols and blockchain networks. It tracks lending APYs for major stablecoins (USDC, USDT, DAI, USDS, USDe) across protocols such as Aave, Compound, Morpho, and Spark.

### Design Principles:
1. **Separation of Concerns**: Ingestion, normalization, storage, risk modeling, backtesting, and presentation are strictly decoupled. No component directly queries across another's boundary.
2. **Zero Execution Footprint by Architecture** *(v1 only; superseded in v2, see §7)*: v1 contained no private key management, no server-side signing and no broadcast; it only prepared unsigned plans for the user's wallet.
3. **Idempotency & Reconstructability**: Every risk score and backtest simulation is fully auditable and deterministic based on stored time-series snapshots and model weights.
4. **Resilience & Failure Isolation**: External API outages or rate limits degrade gracefully via cached/stale data flagging rather than crashing downstream engines.

---

## 2. Component Inventory

| Component | Single Responsibility | Inputs | Outputs | Explicit Non-Goals |
| :--- | :--- | :--- | :--- | :--- |
| **Ingestion Worker** (`src/ingestion/`) | Pulls raw pool yields and metadata from external APIs on schedule with retry/backoff. | External API endpoints (DeFiLlama yields), schedule trigger, HTTP config. | Raw API payloads stamped with fetch timestamp and source metadata. | Does NOT validate schemas, filter tokens, compute metrics, or write to domain DB tables. |
| **Normalizer / Validator** (`src/normalizer/`) | Sanitizes heterogeneous schema formats, filters allowed stablecoins and minimum TVL, deduplicates. | Raw API payloads, filter thresholds (`min_tvl`, allowed symbols). | Validated, strongly-typed `NormalizedPool` and `NormalizedSnapshot` objects. | Does NOT fetch data, calculate risk rankings, or manage persistent database connections. |
| **Time-Series Store** (`src/storage/`) | Manages relational and time-series persistence, ensuring idempotent writes and time-window queries. | Normalized pool metadata and snapshot records; date/window query parameters. | Persisted database records, historical series slices. | Does NOT alter data, compute financial metrics, or expose public HTTP endpoints. |
| **Risk Scoring Engine** (`src/scoring/`) | Stateless computation layer calculating composite risk-adjusted yields penalizing low TVL, age, volatility, and chain risk. | Historical snapshot slices (e.g., trailing 30d), parameter weights, chain risk matrix. | Ranked pool scores with breakdown of sub-penalties and plain-English rationale. | Does NOT pull directly from external APIs, does NOT hold persistent state, does NOT trigger notifications. |
| **Backtest Engine** (`src/backtest/`) | Simulates historical capital allocation strategies (e.g. chain-hopping vs. benchmark static holding) accounting for friction. | Historical scored time-series, strategy parameters (rebalance freq, gas/bridge costs, churn buffer). | Cumulative returns, Sharpe ratio, drawdown profiles, transaction logs, benchmark comparison. | Does NOT execute live swaps, does NOT run on automated cron (on-demand only). |
| **Alerting Service** (`src/alerting/`) | Monitors scores, APY spikes, and sudden TVL contractions for early risk detection. | Computed risk scores, threshold configuration, notification targets (Webhook/Email). | Dispatched advisory alerts with metric deltas. | Does NOT execute defensive withdrawals or trade actions. Advisory only. |
| **API Layer** (`src/api/`) | High-performance FastAPI interface exposing sanitized analytical queries to client applications. | Client HTTP requests, query parameters (chain, symbol, date range). | JSON API responses conforming to external contracts. | Does NOT allow write access from clients, does NOT expose raw database queries. |
| **Frontend Dashboard** (`src/frontend/`) | Next.js App Router presentation dashboard rendering rankings, charts, and strategy backtests. | API responses from FastAPI Gateway. | Interactive UI (sortable tables, Recharts visualizations, disclaimer banners). | Does NOT access DB directly, does NOT talk to third-party DeFi APIs, contains no trading widgets. |

---

## 3. Interaction Map & Sequence

### End-to-End Workflow Diagram
```mermaid
flowchart TD
    subgraph External["External World"]
        DeFiLlama["DeFiLlama Yields API"]
    end

    subgraph IngestionBoundary["Ingestion & Normalization Layer"]
        Cron["Cron / CLI Scheduler"] -->|Triggers| IngestionWorker["Ingestion Worker\n(src/ingestion)"]
        IngestionWorker -->|HTTP GET with Retries| DeFiLlama
        DeFiLlama -.->|Raw JSON| IngestionWorker
        IngestionWorker -->|Raw Payload Stream| Normalizer["Normalizer & Validator\n(src/normalizer)"]
        Normalizer -->|Filters: TVL >= $20M & Stables| Normalizer
    end

    subgraph StorageBoundary["Storage Layer (Data Core)"]
        Normalizer -->|Idempotent Upsert| TimeSeriesStore[("Time-Series Store\n(SQLite / PostgreSQL)")]
    end

    subgraph AnalyticalBoundary["Analytical & Modeling Layer (Stateless)"]
        ScoringEngine["Risk Scoring Engine\n(src/scoring)"] -->|Queries Trailing Snapshots| TimeSeriesStore
        ScoringEngine -->|Persists Computed Scores| TimeSeriesStore
        BacktestEngine["Backtest Engine\n(src/backtest)"] -->|Reads Historical Rates| TimeSeriesStore
    end

    subgraph ServingBoundary["Serving & Presentation Layer"]
        FastAPI["FastAPI Analytical Gateway\n(src/api)"] -->|Read-Only Queries| TimeSeriesStore
        FastAPI -->|On-Demand Simulation Run| BacktestEngine
        Dashboard["Next.js 14 Dashboard\n(src/frontend)"] -->|HTTP / JSON (Read-Only)| FastAPI
        Alerting["Advisory Alerting Service\n(src/alerting)"] -->|Polls Anomaly Signals| TimeSeriesStore
    end

    classDef core fill:#1e293b,stroke:#3b82f6,stroke-width:2px,color:#fff;
    classDef storage fill:#0f172a,stroke:#10b981,stroke-width:2px,color:#fff;
    classDef ext fill:#18181b,stroke:#f59e0b,stroke-width:2px,color:#fff;
    class IngestionWorker,Normalizer,ScoringEngine,BacktestEngine,FastAPI,Alerting,Dashboard core;
    class TimeSeriesStore storage;
    class DeFiLlama ext;
```

### Execution Flow Sequence:
1. **Scheduled Ingestion**: An isolated runner triggers the `IngestionWorker`.
2. **Resilient Pull**: `IngestionWorker` calls DeFiLlama yields endpoint with exponential backoff (tenacity), circuit breaking, and user-agent spoof prevention.
3. **Pipelined Normalization**: The raw payload is passed to `Normalizer`.
4. **Validation & Filtering**: The normalizer discards records that fail contract validation, have $< \$20\text{M}$ TVL, or are not in the approved stablecoin registry (`USDC`, `USDT`, `DAI`, `USDS`, `USDe`).
5. **Idempotent Persistence**: The `TimeSeriesStore` performs atomic upserts on static pool dimensions and appends timestamped snapshots with unique constraints `(pool_id, timestamp)`.
6. **Stateless Scoring**: The `RiskScoringEngine` reads trailing $N$ days of snapshots to calculate rolling volatility ($\sigma_{\text{APY}}$), protocol age, TVL fragility, and composite scores.
7. **Serving & Presentation**: The `API Layer` queries indexed snapshots and scores, presenting clean data contracts to the `Frontend`.

---

## 4. Data Contracts & Schemas

### Boundary 1: Ingestion $\rightarrow$ Normalizer (Raw Payload)
```json
{
  "pool": "747c1d2a-c668-4682-b9f9-296708a3dd90",
  "chain": "Ethereum",
  "project": "aave-v3",
  "symbol": "USDC",
  "tvlUsd": 125000000.0,
  "apy": 5.42,
  "apyBase": 5.10,
  "apyReward": 0.32,
  "ilRisk": "no",
  "underlyingTokens": ["0xa0b86991c6218b36c1d19d4a2e9eb0ce3606eb48"],
  "poolMeta": "Core Instance",
  "mu": 5.2,
  "sigma": 0.15,
  "apyPct1D": 0.05,
  "apyPct7D": -0.12,
  "apyPct30D": 0.45,
  "apyMean30d": 5.18
}
```

### Boundary 2: Normalizer $\rightarrow$ Time-Series Store (Domain Entities)
```python
class NormalizedPool(BaseModel):
    pool_id: str                      # UUID from external source
    chain: str                        # Canonical chain name (e.g., 'Ethereum', 'Arbitrum')
    project: str                      # Canonical protocol name (e.g., 'aave-v3')
    symbol: str                       # Normalized uppercase symbol ('USDC')
    underlying_tokens: list[str] = [] # Contract addresses
    pool_meta: str | None = None      # Market variant / tier
    created_at: datetime
    updated_at: datetime

class NormalizedSnapshot(BaseModel):
    pool_id: str
    timestamp: datetime               # ISO 8601 UTC timestamp
    tvl_usd: float                    # Total Value Locked in USD
    apy: float                        # Net annual percentage yield (%)
    apy_base: float | None = None     # Base organic lending yield (%)
    apy_reward: float | None = None   # Token incentive reward yield (%)
    il_risk: str = "no"               # Impermanent loss flag
    mu: float | None = None           # Moving average metric
    sigma: float | None = None        # Volatility metric
    apy_pct_1d: float | None = None
    apy_pct_7d: float | None = None
    apy_pct_30d: float | None = None
    apy_mean_30d: float | None = None
```

### Boundary 3: Store $\rightarrow$ Scoring Engine $\rightarrow$ API
```python
class PoolRiskScore(BaseModel):
    pool_id: str
    symbol: str
    project: str
    chain: str
    headline_apy: float
    rolling_30d_avg_apy: float
    rolling_30d_volatility: float
    tvl_usd: float
    tvl_score: float                  # 0.0 - 1.0 (penalizes low TVL)
    volatility_penalty: float         # Penalty deduction based on APY standard deviation
    chain_risk_tier: str              # Tier 1 (L1), Tier 2 (Major L2), Tier 3 (Alt L1)
    chain_risk_score: float           # Penalty weight
    composite_score: float            # Final normalized risk-adjusted score (0-100)
    explanation: str                  # Plain-English human-readable rationale
    scored_at: datetime
```

---

## 5. Non-Functional Requirements (NFRs)

1. **Auditability**:
   - Every composite score is deterministic and reproducible. Given a snapshot dataset and a configuration version of risk weights, the score output is identical.
   - Raw DeFiLlama pool IDs are preserved across all layers to ensure third-party verification against public block explorers and DeFiLlama dashboards.
2. **Idempotency**:
   - Database operations use compound primary/unique keys `(pool_id, timestamp)`.
   - Running the ingestion script multiple times within the same hour/day executes `INSERT OR IGNORE` or updates existing records without duplicating historical series.
3. **Failure Isolation**:
   - External network or API errors are captured and logged with structured context. Downstream components (Scorer, API) operate seamlessly on the most recent valid snapshot rather than terminating.
4. **Structural Non-Execution Constraint** *(v1 only; v2 replaces this with the signer boundary in §7.4)*:
   - The application does not import `web3.py`, `eth_account`, or private key management tooling. This structural limitation guarantees that no credentials can be leaked or leveraged for fund transfers.
5. **Extensibility**:
   - Adding alternative yield providers (e.g. direct on-chain RPC calls, Morpho Blue GraphQL API) requires only a new adapter adhering to the `IngestionWorker` protocol.

---

## 6. Tech Stack & Architectural Justification

| Technology | Purpose | Justification for Quant/Fintech Portfolio | Production Alternative |
| :--- | :--- | :--- | :--- |
| **Python 3.12** | Core Backend, Ingestion, Normalization, Scorer | Premier language for quant modeling, data science, and financial backtesting. Enables vectorized numerical logic (NumPy/Pandas). | Rust / Go for ultra-low-latency microsecond execution pipelines. |
| **Pydantic v2** | Contract Validation | Provides compile-time typing, high-speed Rust-based serialization, and strict runtime type safety at system boundaries. | Protobuf / gRPC for cross-service RPC. |
| **SQLite (with WAL mode)** | Time-Series Persistence | Zero-config, file-based persistence for local portfolio reproducibility without requiring Docker/external DB services. | PostgreSQL + TimescaleDB for multi-terabyte distributed time-series. |
| **HTTPX + Tenacity** | Resilient Networking | Modern async/sync HTTP client with connection pooling, retries, and exponential backoff. | Distributed queue worker (Celery + RabbitMQ / AWS SQS). |
| **FastAPI** | REST API Layer | Asynchronous, auto-generating OpenAPI documentation, native Pydantic integration. | Internal gRPC gateway. |
| **Next.js 14 (App Router) + Tailwind + Recharts** | Frontend Presentation | Server-side rendering (SSR), clean responsive UI, interactive financial time-series visualization. | Enterprise React/Next.js dashboard. |

---

## 7. v2: Stavlos AI risk-first trading agent

### 7.1 Tick pipeline

```mermaid
flowchart LR
    A[DexAdapter<br/>Simulated / Replay / HskSwap] -->|raw records| B[SnapshotBuilder<br/>validate · stale · outliers · quality]
    B --> G[Emergency Guardian<br/>exits FIRST every tick]
    B --> C[OpportunityEngine<br/>regime rules v1 · scanners · net-profit calculator]
    C -->|screened candidates| D[Fact sheet<br/>numbers + sanitized ids only]
    D --> E[Committee<br/>Scout/Quant + Bear → deterministic orchestrator]
    E --> F[Risk Guardian<br/>deterministic · final veto · REDUCE loop]
    F -->|approved| H[Pre-trade validator<br/>fresh quote · min-out · deadline]
    H --> I{Executor}
    I -->|default| J[PaperExecutor]
    I -->|gated| K[ChainExecutor → TxGuard → Signer]
    J & K --> L[Portfolio · fills]
    E & F & H & I --> P[(Trade Passport<br/>hash-chained events)]
    G --> P
```

| Module | Responsibility | Deterministic? |
|---|---|---|
| `src/blockchain` | `DexAdapter`, CPMM math, Simulated / Replay / HskSwap (placeholders) adapters, calldata encode/decode | yes |
| `src/trading` | snapshots + validation, net-profit calculator, triangular / cross-pool / momentum scanners, regime table | yes |
| `src/agents` | fact sheet, Scout and Bear agents (stub or LLM), output audits, fail-closed orchestrator | orchestrator yes; agents may be LLMs |
| `src/settings` | four knobs + stop-loss / exit settings with hard limits, versioned store with audit | yes |
| `src/risk` | Risk Guardian, pre-trade validator, kill switch | yes |
| `src/guardian` | Emergency Guardian, idempotent exit state machine | yes |
| `src/execution` | paper executor, chain executor, TxGuard, live gate, **signer boundary** | yes |
| `src/portfolio` | positions, fills, paper ledger, mark-to-market, scorecard | yes |
| `src/passport` | Trade Passport store, hash/verify, counterfactuals | yes |
| `src/copilot` | chat over a fixed tool set, proposals, deterministic confirmation, audit | router yes; chat may be LLM |
| `src/yield_fallback` | idle-USDC recommendation reusing the v1 `RiskScorer` | yes |
| `src/runtime` | `TradingLoop` (one tick) and the process runtime used by the API and MCP | yes |
| `src/advisor` | Fable dev-time advisor. **Never imported by runtime code** (tested) | n/a |

### 7.2 Storage
v2 state lives in `data/trading.db` (gitignored) and v1 data stays in `data/yields.db`. New tables: `kv_state`, `settings_audit`, `positions`, `fills`, `exit_orders` (partial unique index: one active exit per position), `paper_balances`, `passports`, `passport_events` (hash chain), `equity_curve`, `copilot_pending`, `copilot_audit`. v1 tables are also created there so v1 alert dispatchers can be reused.

### 7.3 Decision authority (who can do what)

| Actor | Can | Cannot |
|---|---|---|
| Scout / Bear (LLM or stub) | return a structured opinion | see raw feed text, touch keys, execute, override the Guardian |
| Orchestrator | combine opinions; facts override agents | approve something the calculator marks ineligible |
| Risk Guardian | REJECT, REDUCE, APPROVE new entries | approve a committee REJECT/WAIT |
| Emergency Guardian | exit, pause trading, alert | open new positions |
| Copilot | read; *propose* changes | confirm, sign, submit, change paper/live mode |
| Operator (CLI) | arm/disarm live with the phrase + env | bypass hard limits |

### 7.4 Signer boundary (replaces v1 NFR 4)
`src/execution/signer.py` is the only module that reads a private key (`STAVLOS_LIVE_PRIVATE_KEY`, live mode only). It is imported only by `src/execution/chain.py`. AST tests fail the build if agents, copilot, API, MCP or advisor code imports the signer, the chain executor or the live gate. Before signing, `TxGuard` decodes the exact calldata and checks router, chainId, value=0, amountIn, amountOutMin>0, recipient=own wallet, path and deadline window.

### 7.5 Still true from v1
Ingestion, normalizer, storage, scoring, backtest, alerting, lending and the v1 API and dashboard are unchanged except for the documented items in `docs/decisions.md` (D-002, D-027, D-045, D-049) and the disclaimer text.
