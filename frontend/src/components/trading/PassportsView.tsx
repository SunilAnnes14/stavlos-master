"use client";

import React, { useEffect, useState } from "react";
import { CheckCircle2, Fingerprint, XCircle } from "lucide-react";
import { api, usd } from "@/lib/tradingApi";
import { Passport, PassportRow } from "@/types/trading";
import { Badge } from "./CommandCenter";

const Section: React.FC<{ title: string; children: React.ReactNode; tone?: string }> = ({ title, children, tone }) => (
  <div className="border-2 border-black bg-white">
    <div className={`font-mono text-xs font-black px-3 py-1.5 border-b-2 border-black ${tone ?? "bg-black text-white"}`}>{title}</div>
    <div className="p-3 font-mono text-xs space-y-1">{children}</div>
  </div>
);

const Waterfall: React.FC<{ c: Passport["opportunity"]["costs"] }> = ({ c }) => {
  const rows: [string, number][] = [
    ["Raw edge (mid prices)", c.raw_value_usd - c.initial_value_usd],
    ["− Price impact", -c.price_impact_usd],
    ["− LP fees", -c.trading_fees_usd],
    ["− Gas", -c.gas_usd],
    ["− Other (MEV buffer, leg risk)", -c.other_costs_usd],
  ];
  const max = Math.max(...rows.map(([, v]) => Math.abs(v)), Math.abs(c.net_profit_usd), 1e-9);
  return (
    <div className="space-y-1">
      {rows.concat([["= NET after all costs", c.net_profit_usd]]).map(([label, v], i) => (
        <div key={label} className="grid grid-cols-[190px_1fr_90px] items-center gap-2">
          <span className={i === rows.length ? "font-black" : ""}>{label}</span>
          <div className="h-3 border border-black bg-[#FAF8F5]">
            <div className={`h-full ${v >= 0 ? "bg-[#00E575]" : "bg-[#FF4949]"}`} style={{ width: `${(Math.abs(v) / max) * 100}%` }} />
          </div>
          <span className={`text-right ${i === rows.length ? "font-black" : ""}`}>{usd(v, 4)}</span>
        </div>
      ))}
      <div className="text-[#555] pt-1">Size ${c.initial_value_usd.toFixed(2)} · raw {c.raw_edge_bps.toFixed(1)} bps → net {c.net_return_bps.toFixed(1)} bps · {c.reasons.join("; ")}</div>
    </div>
  );
};

export const PassportsView: React.FC<{ rows: PassportRow[]; selected: string | null; onSelect: (id: string) => void }> = ({
  rows, selected, onSelect,
}) => {
  const [p, setP] = useState<Passport | null>(null);
  const [verify, setVerify] = useState<any>(null);

  useEffect(() => {
    setVerify(null);
    if (!selected) return setP(null);
    api.get<Passport>(`/trading/passports/${selected}`).then(setP).catch(() => setP(null));
  }, [selected]);

  return (
    <div className="grid grid-cols-1 lg:grid-cols-[300px_1fr] gap-4">
      <div className="border-2 border-black bg-white max-h-[720px] overflow-y-auto">
        <div className="bg-black text-white font-mono text-xs font-black px-3 py-2 sticky top-0">TRADE PASSPORTS</div>
        {rows.length === 0 && <div className="p-3 font-mono text-xs">None yet: run a tick.</div>}
        {rows.map((r) => (
          <button key={r.trade_id} onClick={() => onSelect(r.trade_id)}
            className={`w-full text-left p-2 border-b-2 border-black font-mono text-xs ${selected === r.trade_id ? "bg-[#FFE600]" : "hover:bg-[#FAF8F5]"}`}>
            <div className="flex items-center gap-2"><span className="font-black">{r.trade_id}</span><Badge s={r.status} /></div>
            <div>{r.kind} · {r.route}</div>
            <div className="text-[#555]">net {usd(r.net_profit_usd, 4)}{r.realized_pnl_usdc !== null && ` · realized ${usd(r.realized_pnl_usdc)}`}
              {r.counterfactual_pnl_usdc !== null && ` · would-have ${usd(r.counterfactual_pnl_usdc)}`}</div>
          </button>
        ))}
      </div>

      {!p ? (
        <div className="border-2 border-black bg-white p-6 font-mono text-sm">Select a passport to see the thesis, the challenge and the proof.</div>
      ) : (
        <div className="space-y-3">
          <div className="border-2 border-black bg-white shadow-[3px_3px_0px_#000] p-3">
            <div className="flex flex-wrap items-center gap-2 font-mono">
              <span className="text-lg font-black">{p.trade_id}</span><Badge s={p.status} />
              <span className="text-xs border border-black px-1">{p.mode.toUpperCase()}</span>
              <span className="text-xs">{p.strategy.name}@{p.strategy.version}</span>
              <span className="text-xs">regime {p.regime.regime}</span>
              <span className="text-xs">snapshot {p.snapshot.compact.snapshot_id} ({p.snapshot.compact.quality})</span>
            </div>
            <p className="mt-2 font-mono text-xs font-bold">{p.decision_summary}</p>
          </div>

          <Section title="1 · COST BREAKDOWN (deterministic calculator)"><Waterfall c={p.opportunity.costs} /></Section>

          {p.committee && (
            <Section title={`2 · COMMITTEE → ${p.committee.recommendation}`}>
              {p.committee.reports.map((r) => (
                <div key={r.role} className="border border-black p-2 mb-2">
                  <div className="font-black uppercase">
                    {r.role === "scout" ? "Scout / Quant (thesis)" : "Bear (challenge)"} · {r.output?.stance ?? "INVALID"}
                    {r.output && ` (${r.output.confidence.toFixed(2)})`} <span className="font-normal text-[#555]">{r.mode}: {r.model}</span>
                  </div>
                  {r.output && <div className="mt-1">{r.output.thesis}</div>}
                  {r.output?.objections?.length ? (
                    <ul className="list-disc ml-4 mt-1">{r.output.objections.map((o, i) => <li key={i}>{o}</li>)}</ul>
                  ) : null}
                  {r.output?.evidence?.length ? (
                    <div className="mt-1 text-[#555]">evidence: {r.output.evidence.map((e) => `${e.field}=${String(e.value)}`).join(" · ")}</div>
                  ) : null}
                  {(r.errors.length > 0 || r.flags.length > 0) && <div className="mt-1 text-[#d10000]">{[...r.errors, ...r.flags].join("; ")}</div>}
                </div>
              ))}
              <div className="text-[#555]">orchestrator: {p.committee.rationale.join(" → ")}</div>
            </Section>
          )}

          {p.risk_verdict && (
            <Section title={`3 · RISK GUARDIAN (deterministic, final authority) → ${p.risk_verdict.decision}`}
              tone={p.risk_verdict.decision === "REJECT" ? "bg-[#FF4949] text-white" : "bg-[#00E575] text-black"}>
              <div className="mb-1">requested ${p.risk_verdict.requested_size.toFixed(2)} → approved ${p.risk_verdict.approved_size.toFixed(2)} · {p.risk_verdict.policy_version} · {p.risk_verdict.iterations} pass(es)</div>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-x-4">
                {p.risk_verdict.checks.map((c, i) => (
                  <div key={i} className={`flex gap-1 ${c.passed ? "" : "text-[#d10000] font-black"}`}>
                    {c.passed ? <CheckCircle2 className="w-3.5 h-3.5 shrink-0 text-[#008a46]" /> : <XCircle className="w-3.5 h-3.5 shrink-0" />}
                    <span>{c.name}: {c.detail}</span>
                  </div>
                ))}
              </div>
            </Section>
          )}

          {p.execution.length > 0 && (
            <Section title="4 · EXECUTION EVIDENCE">
              {p.execution.map((e, i) => (
                <div key={i}>
                  <span className="font-black uppercase">{e.side}</span> {e.status} · in {e.amount_in.toFixed(6)} → out {e.amount_out.toFixed(6)} · gas ${e.gas_usd.toFixed(4)}
                  {e.slippage_bps !== null && ` · slippage ${e.slippage_bps.toFixed(2)} bps`} · {e.verified ? "VERIFIED (receipt + balances)" : "NOT VERIFIED"}
                  <div className="text-[#555] break-all">tx {e.tx_hash}</div>
                </div>
              ))}
            </Section>
          )}

          {(p.outcome || p.counterfactual) && (
            <Section title="5 · OUTCOME">
              {p.outcome && (
                <div className={p.outcome.realized_pnl_usdc >= 0 ? "text-[#008a46] font-black" : "text-[#d10000] font-black"}>
                  Realized {usd(p.outcome.realized_pnl_usdc, 4)} ({p.outcome.return_pct.toFixed(2)}%) · exit: {p.outcome.exit_reason}
                  {p.outcome.max_loss_pct_seen !== null && ` · worst mark ${p.outcome.max_loss_pct_seen.toFixed(2)}%`}
                </div>
              )}
              {p.counterfactual && (
                <div>Counterfactual: would have made <b>{usd(p.counterfactual.would_have_pnl_usdc, 4)}</b> · {p.counterfactual.method}</div>
              )}
            </Section>
          )}

          <Section title="PROOF" tone="bg-[#38BDF8] text-black">
            <div className="break-all"><Fingerprint className="inline w-3.5 h-3.5 mr-1" />sha256 {p.evidence_hash}</div>
            <button onClick={() => api.get(`/trading/passports/${p.trade_id}/verify`).then(setVerify)}
              className="neo-btn bg-white border-2 border-black text-xs font-bold mt-1">VERIFY HASH + EVENT CHAIN</button>
            {verify && (
              <div className={verify.ok ? "text-[#008a46] font-black" : "text-[#d10000] font-black"}>
                {verify.ok ? `✓ verified: ${verify.events} chained events, hash matches` : `✗ ${verify.problems.join("; ")}`}
              </div>
            )}
          </Section>
        </div>
      )}
    </div>
  );
};
