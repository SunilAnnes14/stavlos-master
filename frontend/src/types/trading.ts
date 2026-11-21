// v2 trading agent types (mirror the FastAPI /api/v1/trading responses; only fields the UI uses).

export interface SwitchState {
  status: "RUNNING" | "PAUSED" | "HALTED";
  reason: string;
  actor: string;
  at: string;
}

export interface TradingStatus {
  mode: "PAPER" | "LIVE";
  settings_mode: string;
  venue: string;
  venue_is_real_chain: boolean;
  llm_mode: string;
  switch: SwitchState;
  live_gate_problems: string[];
  replay: { tick_index: number; total_ticks: number; note: string; has_next: boolean; ticks_done: number } | null;
  ticks: number;
  disclaimer: string;
}

export interface Decision {
  trade_id: string;
  kind: string;
  route: string;
  raw_edge_bps: number;
  net_profit_usd: number;
  committee: string;
  risk: string;
  status: string;
  why: string;
}

export interface GuardianEvent {
  at: string;
  position_id: string;
  trade_id: string;
  kind: string;
  loss_pct: number | null;
  detail: string;
}

export interface Regime {
  regime: string;
  rules_version: string;
  volatility_pct: number | null;
  trend_pct: number | null;
  reasons: string[];
  policy: { allowed_strategies: string[]; size_multiplier: number; pause_new_entries: boolean };
}

export interface PositionView {
  position: {
    position_id: string;
    trade_id: string;
    asset: string;
    quantity: number;
    initial_quantity: number;
    entry_cost_usdc: number;
    status: string;
    alert_level: string;
    max_loss_pct_seen: number;
    history: string[];
  };
  mark_usdc: number | null;
  unrealized_pnl_usdc: number | null;
  loss_pct: number | null;
}

export interface PortfolioView {
  at: string;
  mode: string;
  cash_usdc: number;
  holdings: { token: string; quantity: number; value_usdc: number | null }[];
  positions: PositionView[];
  closed_positions: number;
  equity_usdc: number;
  starting_equity_usdc: number;
  pnl_today_usdc: number;
  total_pnl_usdc: number;
  unrealized_pnl_usdc: number;
  realized_pnl_usdc: number;
  valuation_warnings: string[];
}

export interface TickReport {
  tick: number;
  at: string;
  snapshot_id: string;
  data_quality: string;
  data_issues: string[];
  regime: Regime;
  engine_summary: string;
  decisions: Decision[];
  guardian_events: GuardianEvent[];
  portfolio: PortfolioView;
  switch: SwitchState;
}

export interface PassportRow {
  trade_id: string;
  status: string;
  kind: string;
  created_at: string;
  route: string;
  size_usd: number;
  raw_edge_bps: number;
  net_profit_usd: number;
  committee: string | null;
  risk: string | null;
  summary: string;
  realized_pnl_usdc: number | null;
  counterfactual_pnl_usdc: number | null;
  evidence_hash: string;
}

export interface CheckResult {
  name: string;
  passed: boolean;
  detail: string;
  value: number | null;
  limit: number | null;
}

export interface AgentReport {
  role: "scout" | "bear";
  mode: string;
  model: string;
  valid: boolean;
  errors: string[];
  flags: string[];
  output: {
    stance: string;
    confidence: number;
    thesis: string;
    evidence: { claim: string; field: string; value: unknown }[];
    assumptions: string[];
    objections: string[];
  } | null;
}

export interface Passport {
  trade_id: string;
  status: string;
  mode: string;
  kind: string;
  strategy: { name: string; version: string };
  decision_summary: string;
  opportunity: {
    route: { hops: { pool_id: string; token_in: string; token_out: string }[] };
    costs: {
      initial_value_usd: number;
      raw_value_usd: number;
      final_value_gross_usd: number;
      price_impact_usd: number;
      trading_fees_usd: number;
      gas_usd: number;
      other_costs_usd: number;
      net_profit_usd: number;
      raw_edge_bps: number;
      net_return_bps: number;
      eligible: boolean;
      reasons: string[];
      notes: string[];
    };
    signal: Record<string, number>;
  };
  snapshot: { compact: { snapshot_id: string; quality: string; taken_at: string; prices_usd: Record<string, number> } };
  regime: Regime;
  committee: { recommendation: string; rationale: string[]; reports: AgentReport[]; contradictions: string[] } | null;
  risk_verdict: {
    decision: string;
    requested_size: number;
    approved_size: number;
    checks: CheckResult[];
    veto_reasons: string[];
    iterations: number;
    policy_version: string;
  } | null;
  execution: {
    side: string;
    status: string;
    tx_hash: string | null;
    amount_in: number;
    amount_out: number;
    gas_usd: number;
    verified: boolean;
    slippage_bps: number | null;
    notes: string[];
  }[];
  outcome: { realized_pnl_usdc: number; return_pct: number; exit_reason: string | null; max_loss_pct_seen: number | null } | null;
  counterfactual: { method: string; would_have_pnl_usdc: number; note: string } | null;
  timeline: string[];
  evidence_hash: string;
}

export interface Scorecard {
  candidates: number;
  trades_taken: number;
  trades_rejected: number;
  trades_expired: number;
  failed_executions: number;
  exit_attempt_failures: number;
  closed_trades: number;
  wins: number;
  losses: number;
  win_rate_pct: number | null;
  net_pnl_usdc: number;
  realized_pnl_usdc: number;
  fees_usd: number;
  gas_usd: number;
  avg_slippage_bps: number | null;
  max_drawdown_pct: number;
  counterfactuals: {
    evaluated: number;
    pending: number;
    losses_avoided_usdc: number;
    profit_missed_usdc: number;
    net_counterfactual_usdc: number;
  } | null;
  disclaimer: string;
}

export interface PendingAction {
  action_id: string;
  kind: string;
  summary: string;
  status: string;
  expires_at: string;
  result: string | null;
}

export interface CopilotReply {
  reply: string;
  mode: string;
  tool_calls: { tool: string; ok: boolean }[];
  pending_actions: PendingAction[];
}
