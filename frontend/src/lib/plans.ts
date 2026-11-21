/**
 * Non-custodial execution plans: types, API calls and injected-wallet helpers.
 * The backend only prepares unsigned transactions; this file hands them to the
 * user's own wallet (MetaMask, Rabby, ...) which is the sole point of consent.
 */
import { createPublicClient, http } from "viem";

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8000/api/v1";

export interface UnsignedTx {
  chain_id: number;
  to: `0x${string}`;
  data: `0x${string}`;
  value: string;
}

export interface PlanStep {
  index: number;
  kind: "transaction" | "attestation";
  action: string;
  title: string;
  description: string;
  chain_id: number;
  chain_name: string;
  tx: UnsignedTx | null;
  status: "blocked" | "ready" | "submitted" | "confirmed" | "failed";
  tx_hash: string | null;
  detail: string | null;
}

export interface ChainMeta {
  chain_id: number;
  name: string;
  rpc_url: string;
  explorer_url: string;
  native_symbol: string;
}

export interface ExecutionPlan {
  plan_id: string;
  kind: "deposit" | "withdraw" | "rotation";
  wallet: string;
  network_mode: string;
  status: "awaiting_signature" | "in_progress" | "completed" | "failed";
  summary: string;
  amount: number | null;
  source_chain: string | null;
  destination_chain: string | null;
  signing_url: string;
  chains: ChainMeta[];
  steps: PlanStep[];
  simulation: Record<string, any> | null;
  consent_notice: string;
}

async function apiJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers || {}) },
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body?.detail || `Request failed (${res.status})`);
  return body as T;
}

export const plansApi = {
  get: (id: string) => apiJson<ExecutionPlan>(`/lending/plans/${id}`),
  submit: (id: string, index: number, txHash: string) =>
    apiJson<ExecutionPlan>(`/lending/plans/${id}/steps/${index}`, {
      method: "POST",
      body: JSON.stringify({ tx_hash: txHash }),
    }),
  deposit: (wallet: string, chain: string, amount: number) =>
    apiJson<ExecutionPlan>(`/lending/plans/deposit`, {
      method: "POST",
      body: JSON.stringify({ wallet_address: wallet, chain, amount }),
    }),
  withdraw: (wallet: string, chain: string, amount: number | null) =>
    apiJson<ExecutionPlan>(`/lending/plans/withdraw`, {
      method: "POST",
      body: JSON.stringify({ wallet_address: wallet, chain, amount }),
    }),
  rotation: (payload: {
    wallet_address: string;
    source_chain: string;
    amount: number;
    destination_chain?: string | null;
    withdraw_from_source_market?: boolean;
    deposit_on_destination?: boolean;
  }) => apiJson<ExecutionPlan>(`/agent/plans/rotation`, { method: "POST", body: JSON.stringify(payload) }),
  markets: () => apiJson<{ network_mode: string; markets: any[] }>(`/lending/markets`),
  positions: (wallet: string) => apiJson<{ positions: any[] }>(`/lending/positions/${wallet}`),
};

// ─── Injected wallet ───

function getProvider(): any {
  const eth = typeof window !== "undefined" ? (window as any).ethereum : null;
  if (!eth) throw new Error("No browser wallet detected. Install MetaMask or Rabby to sign.");
  return eth;
}

export async function ensureChain(chain: ChainMeta): Promise<void> {
  const provider = getProvider();
  const hexId = `0x${chain.chain_id.toString(16)}`;
  const current = await provider.request({ method: "eth_chainId" });
  if (parseInt(current, 16) === chain.chain_id) return;
  try {
    await provider.request({ method: "wallet_switchEthereumChain", params: [{ chainId: hexId }] });
  } catch (err: any) {
    if (err?.code !== 4902) throw err;
    await provider.request({
      method: "wallet_addEthereumChain",
      params: [
        {
          chainId: hexId,
          chainName: chain.name,
          rpcUrls: [chain.rpc_url],
          blockExplorerUrls: [chain.explorer_url],
          nativeCurrency: { name: chain.native_symbol, symbol: chain.native_symbol, decimals: 18 },
        },
      ],
    });
  }
}

/** Asks the user's wallet to sign and send one prepared step. Returns the tx hash. */
export async function signStep(plan: ExecutionPlan, step: PlanStep): Promise<`0x${string}`> {
  if (!step.tx) throw new Error("This step has no transaction to sign yet.");
  const chain = plan.chains.find((c) => c.chain_id === step.tx!.chain_id);
  if (!chain) throw new Error(`Unknown chain ${step.tx.chain_id}`);
  const provider = getProvider();
  const [from] = await provider.request({ method: "eth_requestAccounts" });
  if (from.toLowerCase() !== plan.wallet.toLowerCase()) {
    throw new Error(`Switch your wallet to account ${plan.wallet} — this plan was prepared for it.`);
  }
  await ensureChain(chain);
  return provider.request({
    method: "eth_sendTransaction",
    params: [{ from, to: step.tx.to, data: step.tx.data, value: step.tx.value }],
  });
}

export async function waitForReceipt(chain: ChainMeta, hash: `0x${string}`): Promise<void> {
  const client = createPublicClient({ transport: http(chain.rpc_url) });
  await client.waitForTransactionReceipt({ hash, timeout: 180_000 });
}
