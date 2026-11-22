"use client";

import React, { useEffect, useRef, useState } from "react";
import { Bot, Send } from "lucide-react";
import { api, IS_STATIC_DEMO, staticManifest } from "@/lib/tradingApi";
import { CopilotReply, PendingAction } from "@/types/trading";

interface Msg {
  who: "you" | "copilot";
  text: string;
  meta?: string;
}

const SUGGESTIONS = [
  "show positions",
  "what's my pnl?",
  "why was T-00001 rejected?",
  "set stop loss to 10%",
  "set position size to 15",
  "pause trading",
  "scorecard",
];

export const CopilotPanel: React.FC<{ onChanged: () => void }> = ({ onChanged }) => {
  const [msgs, setMsgs] = useState<Msg[]>([
    { who: "copilot", text: "Ask about positions, P&L, opportunities or any trade. I can propose changes; nothing applies until you confirm." },
  ]);
  const [pending, setPending] = useState<PendingAction[]>([]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [suggestions, setSuggestions] = useState<string[]>(SUGGESTIONS);
  const end = useRef<HTMLDivElement>(null);

  const loadPending = () => api.get<PendingAction[]>("/copilot/pending").then(setPending).catch(() => {});
  useEffect(() => {
    loadPending();
    if (IS_STATIC_DEMO) staticManifest().then((m) => setSuggestions(m.questions)).catch(() => {});
  }, []);
  useEffect(() => end.current?.scrollIntoView({ behavior: "smooth" }), [msgs]);

  const send = async (text: string) => {
    if (!text.trim()) return;
    setMsgs((m) => [...m, { who: "you", text }]);
    setInput("");
    setBusy(true);
    try {
      const r = await api.post<CopilotReply>("/copilot/chat", { message: text });
      setMsgs((m) => [...m, { who: "copilot", text: r.reply, meta: `${r.mode}${r.tool_calls.length ? " · tools: " + r.tool_calls.map((t) => t.tool).join(", ") : ""}` }]);
    } catch (e: any) {
      setMsgs((m) => [...m, { who: "copilot", text: `Error: ${e.message}` }]);
    } finally {
      setBusy(false);
      loadPending();
      onChanged();
    }
  };

  const act = async (a: PendingAction, verb: "confirm" | "cancel") => {
    try {
      const r = await api.post<PendingAction>(`/copilot/${verb}/${a.action_id}`);
      setMsgs((m) => [...m, { who: "copilot", text: `${r.action_id} ${r.status}: ${r.result ?? r.summary}`, meta: "you clicked " + verb }]);
    } catch (e: any) {
      setMsgs((m) => [...m, { who: "copilot", text: `Error: ${e.message}` }]);
    }
    loadPending();
    onChanged();
  };

  return (
    <aside className="border-2 border-black bg-white shadow-[4px_4px_0px_#000] flex flex-col h-[760px] xl:sticky xl:top-4">
      <div className="bg-black text-white font-mono text-xs font-black px-3 py-2 flex items-center gap-2">
        <Bot className="w-4 h-4" /> COPILOT · cannot trade or sign · {IS_STATIC_DEMO ? "static demo: recorded answers" : "changes need your confirmation"}
      </div>
      <div className="flex-1 overflow-y-auto p-3 space-y-2">
        {msgs.map((m, i) => (
          <div key={i} className={`font-mono text-xs border-2 border-black p-2 ${m.who === "you" ? "bg-[#FFE600] ml-6" : "bg-[#FAF8F5] mr-6"}`}>
            <div className="font-black uppercase text-[10px]">{m.who}</div>
            <div className="whitespace-pre-wrap">{m.text}</div>
            {m.meta && <div className="text-[10px] text-[#666] mt-1">{m.meta}</div>}
          </div>
        ))}
        <div ref={end} />
      </div>
      {pending.length > 0 && (
        <div className="border-t-2 border-black p-2 space-y-2 bg-[#FFF5CC]">
          <div className="font-mono text-[10px] font-black uppercase">Pending confirmation</div>
          {pending.map((a) => (
            <div key={a.action_id} className="border-2 border-black bg-white p-2 font-mono text-xs">
              <div><b>{a.action_id}</b> · {a.summary}</div>
              <div className="flex gap-2 mt-1">
                <button onClick={() => act(a, "confirm")} className="neo-btn bg-[#00E575] border-2 border-black text-xs font-bold">CONFIRM</button>
                <button onClick={() => act(a, "cancel")} className="neo-btn bg-white border-2 border-black text-xs font-bold">CANCEL</button>
              </div>
            </div>
          ))}
        </div>
      )}
      <div className="border-t-2 border-black p-2 flex flex-wrap gap-1">
        {suggestions.map((s) => (
          <button key={s} onClick={() => send(s)} disabled={busy}
            className="font-mono text-[10px] border border-black px-1.5 py-0.5 hover:bg-[#FFE600] disabled:opacity-40">{s}</button>
        ))}
      </div>
      <form onSubmit={(e) => { e.preventDefault(); send(input); }} className="border-t-2 border-black p-2 flex gap-2">
        <input value={input} onChange={(e) => setInput(e.target.value)} maxLength={2000} placeholder="Ask the copilot…"
          className="flex-1 border-2 border-black px-2 py-1 font-mono text-xs focus:outline-none focus:bg-[#FFFBE0]" />
        <button disabled={busy} className="neo-btn neo-btn-primary border-2 border-black text-xs font-bold disabled:opacity-40">
          <Send className="w-4 h-4" />
        </button>
      </form>
    </aside>
  );
};
