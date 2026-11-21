"use client";

import React, { useCallback, useEffect, useState } from "react";
import { Landmark, RefreshCw, Wallet } from "lucide-react";
import { useWeb3 } from "@/providers/Web3Provider";
import { plansApi } from "@/lib/plans";
import { PlanExecutor } from "@/components/PlanExecutor";

interface Market {
  chain: string;
  chain_name: string;
  chain_id: number;
  protocol: string;
  supply_apy: number | null;
  utilization: number | null;
  error: string | null;
}

interface Position {
  chain: string;
  chain_name: string;
  protocol: string;
  supplied_balance: number;
  wallet_usdc_balance: number | null;
  total_deposited: number;
  interest_earned: number | null;
  supply_apy: number | null;
  projected_annual_interest: number | null;
}

const fmt = (n: number | null | undefined, d = 2) =>
  n === null || n === undefined ? "—" : n.toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d });

/** Lend USDC into Aave v3 / Compound III and track the interest it earns. */
export const LendingPanel: React.FC<{ initialPlanId?: string | null }> = ({ initialPlanId }) => {
  const { address, isConnected, isDemoMode, connectWallet } = useWeb3();
  const [networkMode, setNetworkMode] = useState<string>("testnet");
  const [markets, setMarkets] = useState<Market[]>([]);
  const [positions, setPositions] = useState<Position[]>([]);
  const [chain, setChain] = useState<string>("Arbitrum");
  const [amount, setAmount] = useState<number>(10);
  const [activePlan, setActivePlan] = useState<string | null>(initialPlanId || null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const m = await plansApi.markets();
      setMarkets(m.markets);
      setNetworkMode(m.network_mode);
      if (address) setPositions((await plansApi.positions(address)).positions);
      setError(null);
    } catch (e: any) {
      setError(e.message);
    } finally {
      setLoading(false);
    }
  }, [address]);

  useEffect(() => {
    load();
  }, [load]);

  const canSign = isConnected && !isDemoMode && !!address;

  const start = async (kind: "deposit" | "withdraw", target: string, full = false) => {
    if (!address) return;
    setError(null);
    try {
      const plan =
        kind === "deposit"
          ? await plansApi.deposit(address, target, amount)
          : await plansApi.withdraw(address, target, full ? null : amount);
      setActivePlan(plan.plan_id);
    } catch (e: any) {
      setError(e.message);
    }
  };

  const totalSupplied = positions.reduce((s, p) => s + p.supplied_balance, 0);
  const totalInterest = positions.reduce((s, p) => s + (p.interest_earned || 0), 0);
  const totalProjected = positions.reduce((s, p) => s + (p.projected_annual_interest || 0), 0);

  return (
    <div className="space-y-6">
      <div className="bg-white border-2 border-black shadow-[4px_4px_0px_#000] p-6 space-y-5">
        <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 pb-4 border-b-2 border-black">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 bg-black text-[#00E575] flex items-center justify-center border-2 border-black">
              <Landmark className="w-6 h-6 stroke-[2.5]" />
            </div>
            <div>
              <h3 className="text-xl font-display font-black text-black uppercase">USDC LENDING</h3>
              <p className="text-xs text-[#444] font-mono font-bold">
                Lend into Aave v3 / Compound III · earn live supply interest · you sign every transaction
              </p>
            </div>
            {networkMode === "testnet" && (
              <span className="bg-[#FFE600] border border-black font-mono font-black text-[11px] px-2 py-0.5">TESTNET</span>
            )}
          </div>
          <button onClick={load} disabled={loading} className="neo-btn font-mono font-black text-xs">
            <RefreshCw className={`w-3.5 h-3.5 stroke-[3] ${loading ? "animate-spin" : ""}`} />
            <span>REFRESH RATES</span>
          </button>
        </div>

        {/* Markets */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
          {markets.map((m) => (
            <button
              key={m.chain}
              onClick={() => setChain(m.chain)}
              className={`text-left p-3.5 border-2 border-black ${chain === m.chain ? "bg-[#FFE600] shadow-[4px_4px_0px_#000]" : "bg-white shadow-[2px_2px_0px_#000]"}`}
            >
              <div className="font-display font-black uppercase text-sm">{m.chain_name}</div>
              <div className="font-mono text-[11px] font-bold text-[#555]">{m.protocol}</div>
              <div className="mt-2 font-mono text-2xl font-black">{m.error ? "—" : `${fmt(m.supply_apy)}%`}</div>
              <div className="font-mono text-[10px] font-bold text-[#555]">
                {m.error ? "RPC unavailable" : "SUPPLY APY (LIVE)"}
                {m.utilization !== null && m.utilization > 0.98 && " · high utilization: withdrawals may be delayed"}
              </div>
            </button>
          ))}
        </div>

        {/* Deposit form */}
        <div className="flex flex-col sm:flex-row sm:items-end gap-3 bg-[#FAF8F5] border-2 border-black p-4 font-mono text-xs">
          <div>
            <label className="block font-black text-[#555] mb-1">AMOUNT (USDC)</label>
            <input
              type="number"
              min={0}
              step="any"
              value={amount}
              onChange={(e) => setAmount(Number(e.target.value))}
              className="w-40 bg-white border-2 border-black p-2 font-bold focus:outline-none"
            />
          </div>
          {canSign ? (
            <>
              <button onClick={() => start("deposit", chain)} disabled={amount <= 0} className="neo-btn neo-btn-primary font-black">
                LEND {fmt(amount)} USDC ON {chain.toUpperCase()}
              </button>
              <button onClick={() => start("withdraw", chain)} disabled={amount <= 0} className="neo-btn font-black">
                WITHDRAW {fmt(amount)}
              </button>
            </>
          ) : (
            <button onClick={connectWallet} className="neo-btn neo-btn-yellow font-black">
              <Wallet className="w-3.5 h-3.5" />
              <span>{isDemoMode ? "DEMO WALLET CAN'T SIGN — CONNECT A REAL WALLET" : "CONNECT WALLET TO LEND"}</span>
            </button>
          )}
        </div>

        {error && <div className="bg-[#FF4949] text-white border-2 border-black p-3 font-mono text-xs font-black">{error}</div>}
      </div>

      {activePlan && (
        <PlanExecutor planId={activePlan} onClose={() => setActivePlan(null)} onCompleted={() => load()} />
      )}

      {/* Positions */}
      {address && (
        <div className="bg-white border-2 border-black shadow-[4px_4px_0px_#000] p-6 space-y-4">
          <h4 className="text-sm font-display font-black uppercase">YOUR LENDING POSITIONS</h4>
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 font-mono">
            {[
              ["SUPPLIED (INCL. INTEREST)", `$${fmt(totalSupplied, 4)}`],
              ["INTEREST EARNED", `+$${fmt(totalInterest, 6)}`],
              ["PROJECTED / YEAR", `+$${fmt(totalProjected, 2)}`],
            ].map(([label, value]) => (
              <div key={label} className="border-2 border-black p-3 bg-[#FAF8F5]">
                <div className="text-[10px] font-black text-[#555]">{label}</div>
                <div className="text-xl font-black">{value}</div>
              </div>
            ))}
          </div>
          <div className="overflow-x-auto">
            <table className="w-full font-mono text-xs">
              <thead>
                <tr className="border-b-2 border-black text-left">
                  <th className="p-2">CHAIN</th>
                  <th className="p-2">PROTOCOL</th>
                  <th className="p-2 text-right">SUPPLIED</th>
                  <th className="p-2 text-right">INTEREST EARNED</th>
                  <th className="p-2 text-right">APY</th>
                  <th className="p-2 text-right">WALLET USDC</th>
                  <th className="p-2"></th>
                </tr>
              </thead>
              <tbody>
                {positions.map((p) => (
                  <tr key={p.chain} className="border-b border-black">
                    <td className="p-2 font-black">{p.chain_name}</td>
                    <td className="p-2">{p.protocol}</td>
                    <td className="p-2 text-right font-black">{fmt(p.supplied_balance, 4)}</td>
                    <td className="p-2 text-right">
                      {p.interest_earned === null ? (p.supplied_balance > 0 ? "n/a*" : "—") : `+${fmt(p.interest_earned, 6)}`}
                    </td>
                    <td className="p-2 text-right">{fmt(p.supply_apy)}%</td>
                    <td className="p-2 text-right">{fmt(p.wallet_usdc_balance)}</td>
                    <td className="p-2 text-right">
                      {canSign && p.supplied_balance > 0 && (
                        <button onClick={() => start("withdraw", p.chain, true)} className="neo-btn font-black text-[10px]">
                          WITHDRAW ALL
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-[10px] font-mono font-bold text-[#555]">
              * Interest is tracked for deposits made through Stavlos. Balances include all accrued interest.
            </p>
          </div>
        </div>
      )}
    </div>
  );
};
