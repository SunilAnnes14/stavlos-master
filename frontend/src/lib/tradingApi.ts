// Thin client for the v2 trading API.
// Normal mode: relative /api/v1 paths, proxied to FastAPI by next.config.mjs rewrites.
// Static demo (NEXT_PUBLIC_STATIC_DEMO=1, used for the Vercel deployment): no backend. Responses
// come from a recorded paper-mode replay in /public/demo (scripts/export_static_demo.py).
const BASE = "/api/v1";

export const IS_STATIC_DEMO = process.env.NEXT_PUBLIC_STATIC_DEMO === "1";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${BASE}${path}`, {
    cache: "no-store",
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      detail = (await res.json()).detail ?? detail;
    } catch {
      /* ignore */
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json() as Promise<T>;
}

// ── static demo backend ──
interface Manifest {
  total_ticks: number;
  generated_at: string;
  questions: string[];
  all_questions: string[];
  note: string;
}

const STEP_KEY = "stavlos-static-step";
const stateCache: Record<number, Promise<any>> = {};
let manifestP: Promise<Manifest> | null = null;

export function staticManifest(): Promise<Manifest> {
  manifestP ??= fetch("/demo/manifest.json").then((r) => r.json());
  return manifestP;
}

function getStep(): number {
  try {
    return Number(sessionStorage.getItem(STEP_KEY) ?? "0") || 0;
  } catch {
    return 0;
  }
}

function setStep(n: number) {
  try {
    sessionStorage.setItem(STEP_KEY, String(n));
  } catch {
    /* private mode: keep it in memory only for this page load */
  }
  memStep = n;
}
let memStep: number | null = null;
const step = () => memStep ?? getStep();

function loadState(n: number): Promise<any> {
  stateCache[n] ??= fetch(`/demo/state-${String(n).padStart(2, "0")}.json`).then((r) => {
    if (!r.ok) throw new Error(`missing recording for step ${n}`);
    return r.json();
  });
  return stateCache[n];
}

const norm = (q: string) => q.toLowerCase().replace(/[^a-z0-9%\- ]/g, "").replace(/\s+/g, " ").trim();
const DISABLED = "Static demo: this is a read-only recording, so controls and confirmations are disabled. Run it locally for the live version.";

async function staticReq<T>(method: "GET" | "POST", path: string, body?: any): Promise<T> {
  const m = await staticManifest();
  const n = step();
  const s = await loadState(n);
  const p = path.split("?")[0];
  let out: any;

  if (method === "POST" && p === "/trading/tick") {
    if (n >= m.total_ticks) throw new Error("409: replay finished; press RESET to start over");
    setStep(n + 1);
    out = (await loadState(n + 1)).last_tick;
  } else if (method === "POST" && p === "/trading/reset") {
    setStep(0);
    out = { ok: true };
  } else if (method === "POST" && (p.startsWith("/trading/control/") || p.startsWith("/copilot/confirm/") || p.startsWith("/copilot/cancel/"))) {
    throw new Error(`403: ${DISABLED}`);
  } else if (method === "POST" && p === "/copilot/chat") {
    const key = norm(body?.message ?? "");
    const hit = s.copilot[key] ?? s.copilot[key.replace(/ rejected$/, "").replace(/^why was /, "explain ")];
    out = hit ?? {
      reply: `Static demo: I can only answer recorded questions. Try: ${m.questions.join(" · ")}` +
        (s.passports.length ? ` · or "why was ${s.passports[s.passports.length - 1].trade_id} rejected?"` : ""),
      mode: "static", tool_calls: [], pending_actions: [],
    };
  } else if (p === "/trading/status") out = s.status;
  else if (p === "/trading/last-tick") out = s.last_tick;
  else if (p === "/trading/passports") out = s.passports;
  else if (/^\/trading\/passports\/[^/]+\/verify$/.test(p)) out = s.verify[p.split("/")[3]];
  else if (/^\/trading\/passports\/[^/]+$/.test(p)) out = s.passport_docs[p.split("/")[3]];
  else if (p === "/trading/portfolio") out = s.portfolio;
  else if (p === "/trading/scorecard") out = s.scorecard;
  else if (p === "/trading/alerts") out = s.alerts;
  else if (p === "/trading/opportunities") out = s.opportunities;
  else if (p === "/trading/settings") out = s.settings;
  else if (p === "/trading/yield-fallback") out = s.yield_fallback;
  else if (p === "/copilot/pending") out = [];
  if (out === undefined) throw new Error(`404: ${p} not in static recording`);
  return out as T;
}

export const api = {
  get: <T,>(p: string) => (IS_STATIC_DEMO ? staticReq<T>("GET", p) : req<T>(p)),
  post: <T,>(p: string, body?: unknown) =>
    IS_STATIC_DEMO
      ? staticReq<T>("POST", p, body)
      : req<T>(p, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
};

export const usd = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined ? "—" : `${v < 0 ? "-" : v > 0 ? "+" : ""}$${Math.abs(v).toFixed(digits)}`;

export const plain = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined ? "—" : `$${v.toFixed(digits)}`;
