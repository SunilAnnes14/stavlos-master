"use client";

import React from "react";
import { Decision, PortfolioView, TickReport } from "@/types/trading";
import { plain, usd } from "@/lib/tradingApi";

const statusColor: Record<string, string> = {
  REJECTED: "bg-[#FF4949] text-white",
  EXPIRED: "bg-[#FFE600]",
  OPEN: "bg-[#38BDF8]",
  EXECUTED: "bg-[#00E575]",
  CLOSED: "bg-black text-white",
  EXECUTION_FAILED: "bg-[#FF4949] text-white",
};

export const Badge: React.FC<{ s: string | null | undefined }> = ({ s }) => (
  <span className={`font-mono text-[10px] font-black px-1.5 py-0.5 border border-black ${statusColor[s ?? ""] ?? "bg-white"}`}>
    {s ?? "—"}
  </span>
);

const Kpi: React.FC<{ label: string; value: string; tone?: "pos" | "neg" | "neutral" }> = ({ label, value, tone }) => (
  <div className="border-2 border-black bg-white shadow-[3px_3px_0px_#000] p-3">
    <div className="text-[10px] font-mono font-black uppercase text-[#555]">{label}</div>
    <div className={`text-xl font-mono font-black ${tone === "pos" ? "text-[#008a46]" : tone === "neg" ? "text-[#d10000]" : ""}`}>
      {value}
    </div>
  </div>
);

export const CommandCenter: React.FC<{
  tick: TickReport | null;
  history: TickReport[];
  portfolio: PortfolioView | null;
  alerts: any[];
  onOpenPassport: (id: string) => void;
}> = ({ tick, history, portfolio, alerts, onOpenPassport }) => {
  const pnl = portfolio?.pnl_today_usdc ?? 0;
  const events = (tick?.guardian_events ?? []).filter((e) => e.kind !== "MARK");
  const allDecisions: Decision[] = history.flatMap((h) => h.decisions).reverse();

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <Kpi label="Equity (exec. value)" value={plain(portfolio?.equity_usdc)} />
        <Kpi label="P&L today" value={usd(pnl)} tone={pnl > 0 ? "pos" : pnl < 0 ? "neg" : "neutral"} />
        <Kpi label="Open positions" value={String(portfolio?.positions.length ?? 0)} />
        <Kpi label="Data quality" value={tick?.data_quality ?? "—"} tone={tick?.data_quality === "OK" ? "pos" : "neg"} />
      </div>

      {!tick ? (
        <div className="border-2 border-black bg-white p-6 font-mono text-sm">
          No tick yet. Press <b>NEXT TICK</b> to scan the market: snapshot → regime → scanners → committee → Risk Guardian.
        </div>
      ) : (
        <>
          <div className="border-2 border-black bg-white shadow-[3px_3px_0px_#000]">
            <div className="bg-black text-white font-mono text-xs font-black px-3 py-2 flex justify-between">
              <span>TICK {tick.tick} · {tick.snapshot_id}</span>
              <span>{new Date(tick.at).toISOString().slice(11, 19)} UTC</span>
            </div>
            <div className="p-3 space-y-2 font-mono text-xs">
              <div>
                <span className="font-black">REGIME </span>
                <span className="bg-[#FFE600] border border-black px-1 font-black">{tick.regime.regime}</span>
                <span className="ml-2 text-[#555]">{tick.regime.rules_version} · {tick.regime.reasons.join("; ")}</span>
              </div>
              <div><span className="font-black">SCAN </span>{tick.engine_summary}</div>
              {tick.data_issues.length > 0 && (
                <div className="text-[#d10000]"><span className="font-black">DATA ISSUES </span>{tick.data_issues.slice(0, 4).join(" · ")}</div>
              )}
            </div>
          </div>

          {events.length > 0 && (
            <div className="border-2 border-black bg-[#FFF5CC] p-3 font-mono text-xs space-y-1">
              <div className="font-black uppercase">Emergency Guardian</div>
              {events.map((e, i) => (
                <div key={i}>
                  <span className="font-black">{e.kind}</span>
                  {e.loss_pct !== null && <span className="ml-1">({e.loss_pct.toFixed(2)}% loss)</span>}
                  <span className="ml-1 text-[#333]">{e.detail}</span>
                </div>
              ))}
            </div>
          )}
        </>
      )}

      <div className="border-2 border-black bg-white shadow-[3px_3px_0px_#000]">
        <div className="bg-black text-white font-mono text-xs font-black px-3 py-2">DECISIONS (newest first)</div>
        {allDecisions.length === 0 ? (
          <div className="p-3 font-mono text-xs text-[#555]">No candidates sent to the committee yet. Finding nothing is a normal outcome.</div>
        ) : (
          <div className="divide-y-2 divide-black">
            {allDecisions.map((d) => (
              <button key={d.trade_id} onClick={() => onOpenPassport(d.trade_id)}
                className="w-full text-left p-3 font-mono text-xs hover:bg-[#FAF8F5]">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-black">{d.trade_id}</span>
                  <Badge s={d.status} />
                  <span className="uppercase">{d.kind}</span>
                  <span>{d.route}</span>
                  <span>raw {d.raw_edge_bps.toFixed(1)} bps</span>
                  <span className={d.net_profit_usd >= 0 ? "text-[#008a46] font-black" : "text-[#d10000] font-black"}>
                    net {usd(d.net_profit_usd, 4)}
                  </span>
                  <span className="text-[#555]">committee {d.committee} · guardian {d.risk}</span>
                </div>
                <div className="mt-1 text-[#333]">{d.why}</div>
              </button>
            ))}
          </div>
        )}
      </div>

      {alerts.length > 0 && (
        <div className="border-2 border-black bg-white">
          <div className="bg-[#FF4949] text-white font-mono text-xs font-black px-3 py-2">ALERTS</div>
          <div className="divide-y divide-black font-mono text-xs">
            {alerts.slice(0, 8).map((a) => (
              <div key={a.event_id} className="p-2">
                <span className="font-black">{a.severity}</span> · {a.title}: {a.message}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
