"use client";

import React, { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Activity, FastForward, Octagon, Pause, Play, RotateCcw, ShieldAlert, SkipForward } from "lucide-react";
import { api, IS_STATIC_DEMO } from "@/lib/tradingApi";
import { PassportRow, PortfolioView, Scorecard, TickReport, TradingStatus } from "@/types/trading";
import { CommandCenter } from "./CommandCenter";
import { PassportsView } from "./PassportsView";
import { PortfolioPanel } from "./PortfolioPanel";
import { CopilotPanel } from "./CopilotPanel";

type Tab = "command" | "passports" | "portfolio";

export const TradingDashboard: React.FC = () => {
  const [status, setStatus] = useState<TradingStatus | null>(null);
  const [tick, setTick] = useState<TickReport | null>(null);
  const [history, setHistory] = useState<TickReport[]>([]);
  const [passports, setPassports] = useState<PassportRow[]>([]);
  const [portfolio, setPortfolio] = useState<PortfolioView | null>(null);
  const [scorecard, setScorecard] = useState<Scorecard | null>(null);
  const [alerts, setAlerts] = useState<any[]>([]);
  const [tab, setTab] = useState<Tab>("command");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [s, p, pf, sc, al, last] = await Promise.all([
        api.get<TradingStatus>("/trading/status"),
        api.get<PassportRow[]>("/trading/passports"),
        api.get<PortfolioView>("/trading/portfolio"),
        api.get<Scorecard>("/trading/scorecard"),
        api.get<any[]>("/trading/alerts"),
        api.get<TickReport | null>("/trading/last-tick"),
      ]);
      setStatus(s);
      setPassports(p);
      setPortfolio(pf);
      setScorecard(sc);
      setAlerts(al);
      if (last) setTick(last);
      setError(null);
    } catch (e: any) {
      setError(IS_STATIC_DEMO
        ? `Could not load the recorded demo (${e.message}).`
        : `Backend unreachable (${e.message}). Start it with: python -m uvicorn src.api.main:app --port 8000`);
    }
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const step = async (n: number) => {
    setBusy(true);
    try {
      for (let i = 0; i < n; i++) {
        const r = await api.post<TickReport>("/trading/tick");
        setTick(r);
        setHistory((h) => [...h, r]);
      }
    } catch (e: any) {
      if (!String(e.message).startsWith("409")) setError(e.message);
    } finally {
      setBusy(false);
      refresh();
    }
  };

  const reset = async () => {
    setBusy(true);
    try {
      await api.post("/trading/reset");
      setTick(null);
      setHistory([]);
      setSelected(null);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setBusy(false);
      refresh();
    }
  };

  const control = async (action: "pause" | "halt" | "resume") => {
    try {
      await api.post(`/trading/control/${action}`, { reason: `dashboard ${action}` });
    } catch (e: any) {
      setError(e.message);
    }
    refresh();
  };

  const isPaper = status?.mode !== "LIVE";
  const sw = status?.switch.status ?? "RUNNING";

  return (
    <div className="space-y-5">
      {/* Header */}
      <header className="pb-4 border-b-2 border-black flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div className="flex items-center gap-3">
          <div className="w-11 h-11 bg-black text-[#FFE600] border-2 border-black shadow-[3px_3px_0px_0px_#FFE600] flex items-center justify-center">
            <span className="font-display font-black text-xl">ST</span>
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h1 className="text-2xl sm:text-3xl font-display font-black uppercase leading-none">STAVLOS AI</h1>
              <span
                data-testid="mode-badge"
                className={`font-mono font-black text-xs px-2 py-0.5 border-2 border-black uppercase ${
                  isPaper ? "bg-[#00E575] text-black" : "bg-[#FF4949] text-white animate-pulse"
                }`}
              >
                {status ? status.mode : "…"} MODE
              </span>
              <span className="font-mono text-[10px] font-black px-1.5 py-0.5 border border-black bg-white uppercase">
                venue: {status?.venue ?? "…"} · agents: {status?.llm_mode ?? "…"}
              </span>
            </div>
            <p className="text-xs font-mono font-semibold text-[#333] mt-1">
              Every trade has a thesis. Every thesis faces a challenge. Every execution has proof.
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link href="/" className="neo-btn bg-white border-2 border-black shadow-[2px_2px_0px_#000] text-xs font-bold">
            ← V1 YIELD DASHBOARD
          </Link>
          <span
            className={`font-mono text-xs font-black px-2 py-1 border-2 border-black ${
              sw === "RUNNING" ? "bg-white" : sw === "PAUSED" ? "bg-[#FFE600]" : "bg-[#FF4949] text-white"
            }`}
            title={status?.switch.reason}
          >
            SWITCH: {sw}
          </span>
          {sw === "RUNNING" ? (
            <button onClick={() => control("pause")} disabled={IS_STATIC_DEMO} title={IS_STATIC_DEMO ? "Disabled in the static demo" : undefined}
              className="neo-btn neo-btn-yellow border-2 border-black text-xs font-bold disabled:opacity-40">
              <Pause className="w-4 h-4" /> PAUSE
            </button>
          ) : (
            <button onClick={() => control("resume")} disabled={IS_STATIC_DEMO}
              className="neo-btn bg-[#00E575] border-2 border-black text-xs font-bold disabled:opacity-40">
              <Play className="w-4 h-4" /> RESUME
            </button>
          )}
          <button
            onClick={() => control("halt")}
            disabled={IS_STATIC_DEMO}
            className="neo-btn bg-[#FF4949] text-white border-2 border-black text-xs font-bold disabled:opacity-40"
            title={IS_STATIC_DEMO ? "Disabled in the static demo" : "HALT stops everything including exits. Use PAUSE to stop new entries only."}
          >
            <Octagon className="w-4 h-4" /> KILL (HALT)
          </button>
        </div>
      </header>

      {IS_STATIC_DEMO && (
        <div className="border-2 border-black bg-black text-[#FFE600] p-3 font-mono text-xs font-bold">
          STATIC DEMO: a recording of the real system running a paper-mode replay on synthetic pools. No backend, no keys,
          nothing executes. Step through it with NEXT TICK. Controls and copilot confirmations are disabled; the copilot
          answers recorded questions only. Run it locally for the live version.
        </div>
      )}

      {/* Truthful mode banner */}
      <div className={`border-2 border-black p-3 font-mono text-xs font-bold ${isPaper ? "bg-[#FFE600]" : "bg-[#FF4949] text-white"}`}>
        <ShieldAlert className="inline w-4 h-4 mr-1 -mt-0.5" />
        {status?.disclaimer ?? "Connecting…"} LLM agents hold no keys and cannot override the deterministic Risk Guardian.
        A stop-loss is an execution attempt at the next available price, not a guaranteed price.
      </div>

      {error && <div className="border-2 border-black bg-[#FF4949] text-white p-3 font-mono text-xs font-bold">{error}</div>}

      {/* Replay controls */}
      {status?.replay && (
        <div className="border-2 border-black bg-white shadow-[3px_3px_0px_#000] p-3 flex flex-col md:flex-row md:items-center gap-3 justify-between">
          <div className="font-mono text-xs">
            <span className="bg-black text-white px-1.5 py-0.5 font-black mr-2">REPLAY</span>
            step {status.replay.ticks_done}/{status.replay.total_ticks}
            {status.replay.ticks_done > 0 && <span className="ml-2 font-bold">· {status.replay.note}</span>}
            <span className="ml-2 text-[#666]">(synthetic pools, not real HSKSwap data)</span>
          </div>
          <div className="flex gap-2">
            <button disabled={busy || !status.replay.has_next && status.replay.ticks_done > 0} onClick={() => step(1)}
              className="neo-btn neo-btn-primary border-2 border-black text-xs font-bold disabled:opacity-40">
              <SkipForward className="w-4 h-4" /> NEXT TICK
            </button>
            <button disabled={busy} onClick={() => step(status.replay!.total_ticks - status.replay!.ticks_done)}
              className="neo-btn bg-white border-2 border-black text-xs font-bold disabled:opacity-40">
              <FastForward className="w-4 h-4" /> RUN ALL
            </button>
            <button disabled={busy} onClick={reset} className="neo-btn bg-white border-2 border-black text-xs font-bold disabled:opacity-40">
              <RotateCcw className="w-4 h-4" /> RESET
            </button>
          </div>
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-[1fr_380px] gap-5">
        <div className="space-y-4 min-w-0">
          <div className="flex border-2 border-black w-fit">
            {([
              ["command", "COMMAND CENTER"],
              ["passports", `COMMITTEE & PASSPORTS (${passports.length})`],
              ["portfolio", "PORTFOLIO"],
            ] as [Tab, string][]).map(([id, label]) => (
              <button key={id} onClick={() => setTab(id)}
                className={`px-3 py-2 text-xs font-mono font-black border-r-2 last:border-r-0 border-black ${
                  tab === id ? "bg-black text-white" : "bg-white text-black hover:bg-[#FFE600]"}`}>
                {id === "command" && <Activity className="inline w-3.5 h-3.5 mr-1 -mt-0.5" />}
                {label}
              </button>
            ))}
          </div>

          {tab === "command" && (
            <CommandCenter tick={tick} history={history} portfolio={portfolio} alerts={alerts}
              onOpenPassport={(id) => { setSelected(id); setTab("passports"); }} />
          )}
          {tab === "passports" && <PassportsView rows={passports} selected={selected} onSelect={setSelected} />}
          {tab === "portfolio" && <PortfolioPanel portfolio={portfolio} scorecard={scorecard} passports={passports} />}
        </div>
        <CopilotPanel onChanged={refresh} />
      </div>
    </div>
  );
};
