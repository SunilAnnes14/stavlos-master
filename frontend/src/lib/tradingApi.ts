// Thin client for the v2 trading API. Relative path → proxied to FastAPI by next.config.mjs rewrites.
const BASE = "/api/v1";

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

export const api = {
  get: <T,>(p: string) => req<T>(p),
  post: <T,>(p: string, body?: unknown) =>
    req<T>(p, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) }),
};

export const usd = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined ? "—" : `${v < 0 ? "-" : v > 0 ? "+" : ""}$${Math.abs(v).toFixed(digits)}`;

export const plain = (v: number | null | undefined, digits = 2) =>
  v === null || v === undefined ? "—" : `$${v.toFixed(digits)}`;
