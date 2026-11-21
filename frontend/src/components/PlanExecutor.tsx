"use client";

import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Clock, ExternalLink, Lock, PenLine, RefreshCw, ShieldAlert, XCircle } from "lucide-react";
import { ExecutionPlan, PlanStep, plansApi, signStep, waitForReceipt } from "@/lib/plans";

interface PlanExecutorProps {
  planId: string;
  onClose?: () => void;
  onCompleted?: (plan: ExecutionPlan) => void;
}

const STATUS_STYLE: Record<PlanStep["status"], string> = {
  blocked: "bg-[#EEE] text-[#777]",
  ready: "bg-[#FFE600] text-black",
  submitted: "bg-[#FFFCE0] text-black",
  confirmed: "bg-[#00E575] text-black",
  failed: "bg-[#FF4949] text-white",
};

/**
 * Walks the user through a prepared plan. Every transaction is signed in the user's
 * own wallet; the backend verifies each hash on chain before unlocking the next step.
 */
export const PlanExecutor: React.FC<PlanExecutorProps> = ({ planId, onClose, onCompleted }) => {
  const [plan, setPlan] = useState<ExecutionPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busyStep, setBusyStep] = useState<number | null>(null);

  const refresh = useCallback(async () => {
    try {
      const p = await plansApi.get(planId);
      setPlan(p);
      setError(null);
      if (p.status === "completed") onCompleted?.(p);
    } catch (e: any) {
      setError(e.message);
    }
  }, [planId, onCompleted]);

  useEffect(() => {
    refresh();
  }, [refresh]);

  // Poll while something is in flight (submitted tx or Circle attestation).
  useEffect(() => {
    if (!plan) return;
    const waiting = plan.steps.some(
      (s) => s.status === "submitted" || (s.kind === "attestation" && s.status === "ready")
    );
    if (!waiting) return;
    const t = setInterval(refresh, 15_000);
    return () => clearInterval(t);
  }, [plan, refresh]);

  const handleSign = async (step: PlanStep) => {
    if (!plan) return;
    setBusyStep(step.index);
    setError(null);
    try {
      const hash = await signStep(plan, step);
      const chain = plan.chains.find((c) => c.chain_id === step.chain_id)!;
      await waitForReceipt(chain, hash).catch(() => undefined);
      setPlan(await plansApi.submit(plan.plan_id, step.index, hash));
    } catch (e: any) {
      setError(e?.shortMessage || e?.message || "Signature rejected");
    } finally {
      setBusyStep(null);
    }
  };

  if (!plan) {
    return (
      <div className="border-2 border-black bg-white p-4 font-mono text-xs font-bold">
        {error ? `Could not load plan: ${error}` : "Loading plan…"}
      </div>
    );
  }

  const explorer = (chainId: number) => plan.chains.find((c) => c.chain_id === chainId)?.explorer_url;

  return (
    <div className="bg-white border-2 border-black shadow-[4px_4px_0px_#000] p-5 space-y-4">
      <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3 pb-3 border-b-2 border-black">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="bg-black text-[#FFE600] font-mono font-black text-[11px] px-2 py-0.5 uppercase">
              {plan.kind} plan · {plan.network_mode}
            </span>
            <span className="font-mono text-[11px] font-bold text-[#555]">{plan.plan_id}</span>
          </div>
          <p className="mt-1.5 text-sm font-display font-black text-black uppercase">{plan.summary}</p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button onClick={refresh} className="neo-btn font-mono font-black text-xs">
            <RefreshCw className="w-3.5 h-3.5 stroke-[3]" />
            <span>REFRESH</span>
          </button>
          {onClose && (
            <button onClick={onClose} className="neo-btn font-mono font-black text-xs">
              CLOSE
            </button>
          )}
        </div>
      </div>

      <div className="flex items-start gap-2 bg-[#FFE600] border-2 border-black p-3 text-xs font-mono font-bold text-black">
        <Lock className="w-4 h-4 mt-0.5 shrink-0 stroke-[3]" />
        <span>{plan.consent_notice}</span>
      </div>

      <ol className="space-y-2">
        {plan.steps.map((step) => {
          const url = step.tx_hash ? `${explorer(step.chain_id)}/tx/${step.tx_hash}` : null;
          const canSign = step.kind === "transaction" && (step.status === "ready" || step.status === "failed");
          return (
            <li key={step.index} className="border-2 border-black p-3 bg-[#FAF8F5] flex flex-col md:flex-row md:items-center justify-between gap-3">
              <div className="space-y-1 min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono font-black text-xs">#{step.index + 1}</span>
                  <span className="font-display font-black text-sm uppercase text-black">{step.title}</span>
                  <span className={`font-mono font-black text-[10px] px-1.5 py-0.5 border border-black uppercase ${STATUS_STYLE[step.status]}`}>
                    {step.status}
                  </span>
                  <span className="font-mono text-[10px] font-bold text-[#555]">{step.chain_name}</span>
                </div>
                <p className="text-[11px] font-mono font-bold text-[#444]">{step.description}</p>
                {step.detail && <p className="text-[11px] font-mono font-black text-black">{step.detail}</p>}
                {url && (
                  <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-[11px] font-mono font-black underline">
                    {step.tx_hash!.slice(0, 18)}… <ExternalLink className="w-3 h-3" />
                  </a>
                )}
              </div>
              <div className="shrink-0">
                {step.status === "confirmed" && <CheckCircle2 className="w-6 h-6 stroke-[3]" />}
                {step.kind === "attestation" && step.status === "ready" && (
                  <span className="flex items-center gap-1 font-mono text-xs font-black">
                    <Clock className="w-4 h-4 stroke-[3] animate-pulse" /> WAITING ON CIRCLE
                  </span>
                )}
                {step.status === "submitted" && <RefreshCw className="w-5 h-5 stroke-[3] animate-spin" />}
                {canSign && (
                  <button
                    onClick={() => handleSign(step)}
                    disabled={busyStep !== null}
                    className="neo-btn neo-btn-primary font-mono font-black text-xs"
                  >
                    {step.status === "failed" ? <XCircle className="w-3.5 h-3.5" /> : <PenLine className="w-3.5 h-3.5" />}
                    <span>{busyStep === step.index ? "CHECK YOUR WALLET…" : step.status === "failed" ? "SIGN AGAIN" : "SIGN IN WALLET"}</span>
                  </button>
                )}
              </div>
            </li>
          );
        })}
      </ol>

      {plan.status === "completed" && (
        <div className="flex items-center gap-2 bg-[#00E575] border-2 border-black p-3 font-mono text-xs font-black">
          <CheckCircle2 className="w-4 h-4 stroke-[3]" /> ALL STEPS CONFIRMED ON CHAIN.
        </div>
      )}
      {error && (
        <div className="flex items-center gap-2 bg-[#FF4949] text-white border-2 border-black p-3 font-mono text-xs font-black">
          <ShieldAlert className="w-4 h-4 stroke-[3]" /> {error}
        </div>
      )}
    </div>
  );
};
