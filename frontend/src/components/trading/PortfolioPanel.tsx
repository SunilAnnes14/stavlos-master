"use client";

import React, { useEffect, useState } from "react";
import { api, plain, usd } from "@/lib/tradingApi";
import { PassportRow, PortfolioView, Scorecard } from "@/types/trading";

const Stat: React.FC<{ k: string; v: string; tone?: "pos" | "neg" }> = ({ k, v, tone }) => (
  <div className="border-2 border-black bg-white p-2">
    <div className="text-[10px] font-mono font-black uppercase text-[#555]">{k}</div>
    <div className={`font-mono font-black ${tone === "pos" ? "text-[#008a46]" : tone === "neg" ? "text-[#d10000]" : ""}`}>{v}</div>
  </div>
);

const tone = (v: number | null | undefined) => (v === null || v === undefined ? undefined : v > 0 ? "pos" : v < 0 ? "neg" : undefined);

export const PortfolioPanel: React.FC<{ portfolio: PortfolioView | null; scorecard: Scorecard | null; passports: PassportRow[] }> = ({
  portfolio, scorecard, passports,
}) => {
  const [yieldRec, setYieldRec] = useState<any>(null);
  useEffect(() => {
    api.get("/trading/yield-fallback").then(setYieldRec).catch(() => setYieldRec(null));
  }, [portfolio?.cash_usdc]);
  const closed = passports.filter((p) => p.realized_pnl_usdc !== null);
  const sc = scorecard;

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Stat k={`Equity (${portfolio?.mode ?? "?"})`} v={plain(portfolio?.equity_usdc)} />
        <Stat k="Cash USDC" v={plain(portfolio?.cash_usdc)} />
        <Stat k="Realized P&L" v={usd(portfolio?.realized_pnl_usdc)} tone={tone(portfolio?.realized_pnl_usdc)} />
        <Stat k="Unrealized P&L" v={usd(portfolio?.unrealized_pnl_usdc)} tone={tone(portfolio?.unrealized_pnl_usdc)} />
      </div>

      <div className="border-2 border-black bg-white">
        <div className="bg-black text-white font-mono text-xs font-black px-3 py-2">OPEN POSITIONS (marked at executable exit quotes, net of fees + gas)</div>
        {!portfolio?.positions.length ? (
          <div className="p-3 font-mono text-xs">No open positions.</div>
        ) : (
          portfolio.positions.map((pv) => (
            <div key={pv.position.position_id} className="p-3 border-b-2 border-black font-mono text-xs">
              <div className="flex flex-wrap gap-3">
                <span className="font-black">{pv.position.position_id}</span>
                <span>{pv.position.quantity.toFixed(4)} {pv.position.asset}</span>
                <span>cost {plain(pv.position.entry_cost_usdc, 4)}</span>
                <span>mark {plain(pv.mark_usdc, 4)}</span>
                <span className={pv.unrealized_pnl_usdc !== null && pv.unrealized_pnl_usdc < 0 ? "text-[#d10000] font-black" : "text-[#008a46] font-black"}>
                  {usd(pv.unrealized_pnl_usdc, 4)} ({pv.loss_pct !== null ? `${(-pv.loss_pct).toFixed(2)}%` : "—"})
                </span>
                <span className="border border-black px-1">{pv.position.status} / {pv.position.alert_level}</span>
              </div>
              <div className="text-[#555] mt-1">Stop-loss is an execution attempt at the next available price, not a guaranteed price.</div>
            </div>
          ))
        )}
      </div>

      <div className="border-2 border-black bg-white">
        <div className="bg-black text-white font-mono text-xs font-black px-3 py-2">TRADE HISTORY (realized)</div>
        {closed.length === 0 ? <div className="p-3 font-mono text-xs">No closed trades yet.</div> : closed.map((p) => (
          <div key={p.trade_id} className="p-2 border-b border-black font-mono text-xs">
            <span className="font-black">{p.trade_id}</span> {p.kind} {p.route} ·{" "}
            <span className={p.realized_pnl_usdc! >= 0 ? "text-[#008a46] font-black" : "text-[#d10000] font-black"}>{usd(p.realized_pnl_usdc, 4)}</span>
          </div>
        ))}
      </div>

      {sc && (
        <div className="border-2 border-black bg-white shadow-[3px_3px_0px_#000]">
          <div className="bg-[#FFE600] font-mono text-xs font-black px-3 py-2 border-b-2 border-black">SCORECARD (computed from stored passports)</div>
          <div className="p-3 grid grid-cols-2 md:grid-cols-4 gap-2">
            <Stat k="Net P&L after costs" v={usd(sc.net_pnl_usdc)} tone={tone(sc.net_pnl_usdc)} />
            <Stat k="Max drawdown" v={`${sc.max_drawdown_pct.toFixed(2)}%`} />
            <Stat k="Win rate" v={sc.win_rate_pct === null ? "—" : `${sc.win_rate_pct.toFixed(0)}% (${sc.wins}W/${sc.losses}L)`} />
            <Stat k="Taken / rejected" v={`${sc.trades_taken} / ${sc.trades_rejected}`} />
            <Stat k="Avg slippage" v={sc.avg_slippage_bps === null ? "—" : `${sc.avg_slippage_bps.toFixed(2)} bps`} />
            <Stat k="Failed executions" v={`${sc.failed_executions} (+${sc.exit_attempt_failures} exit retries)`} />
            <Stat k="Losses avoided" v={plain(sc.counterfactuals?.losses_avoided_usdc ?? 0)} tone="pos" />
            <Stat k="Profit missed" v={plain(sc.counterfactuals?.profit_missed_usdc ?? 0)} tone="neg" />
          </div>
          <div className="px-3 pb-3 font-mono text-[11px] text-[#555]">{sc.disclaimer}</div>
        </div>
      )}

      {yieldRec && (
        <div className="border-2 border-black bg-white">
          <div className="bg-[#38BDF8] font-mono text-xs font-black px-3 py-2 border-b-2 border-black">IDLE USDC · YIELD FALLBACK (v1 risk scorer, recommendation only)</div>
          <div className="p-3 font-mono text-xs space-y-1">
            {yieldRec.ideas.map((i: any) => (
              <div key={`${i.project}-${i.chain}`}>
                <span className="font-black">{i.project}</span> on {i.chain}: {i.risk_adjusted_apy.toFixed(2)}% risk-adjusted
                ({i.headline_apy.toFixed(2)}% headline) ≈ {plain(i.est_annual_usdc)}/yr on {plain(yieldRec.idle_usdc)}
              </div>
            ))}
            <div className="text-[#555]">{yieldRec.note}</div>
          </div>
        </div>
      )}
    </div>
  );
};
