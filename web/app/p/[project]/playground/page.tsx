"use client";
import { useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Button, Card, ErrorBox, Field, inputCls, PageHeader } from "@/components/ui";

type Msg = { role: "system" | "user" | "assistant"; content: string };
type Reply = { choices: { message: { content: string } }[]; usage: { prompt_tokens: number; completion_tokens: number };
  served_by?: { base_model: string; adapter: boolean; device: string; seconds: number }; runtime?: string };

export default function Playground() {
  const { project } = useProject();
  const eps = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${qs({ project_id: project.id })}`), [project.id]);
  const [endpoint, setEndpoint] = useState("");
  const [system, setSystem] = useState("");
  const [text, setText] = useState("");
  const [history, setHistory] = useState<Msg[]>([]);
  const [last, setLast] = useState<Reply | null>(null);
  const [temperature, setTemperature] = useState(0.3);
  const [maxTokens, setMaxTokens] = useState(256);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<unknown>(null);
  const deployed = (eps.data?.items ?? []).filter((e) => e.routes.length);
  const chosen = endpoint || deployed[0]?.id || "";
  const ep = deployed.find((e) => e.id === chosen);

  const send = async () => {
    if (!text.trim()) return;
    const convo: Msg[] = [...history, { role: "user", content: text }];
    setHistory(convo); setText(""); setBusy(true);
    try {
      const messages = [...(system ? [{ role: "system", content: system }] : []), ...convo];
      const r = await api<Reply>(`/v1/playground/chat${qs({ project_id: project.id })}`, { method: "POST",
        body: JSON.stringify({ endpoint_id: chosen, messages, temperature, max_tokens: maxTokens }) });
      setHistory([...convo, { role: "assistant", content: r.choices[0].message.content }]);
      setLast(r); setErr(null);
    } catch (e) { setErr(e); setHistory(history); setText(text); }
    setBusy(false);
  };

  return (
    <>
      <PageHeader title="Playground" subtitle="Chat through the gateway. The console proxies each request and stores no prompts or replies." />
      <ErrorBox error={eps.error || err} />
      <div className="grid gap-4 lg:grid-cols-[2fr_1fr]">
        <Card>
          <div className="mb-3 flex flex-wrap items-end gap-3">
            <div className="min-w-64 flex-1"><Field label="Endpoint" htmlFor="ep">
              <select id="ep" className={inputCls} value={chosen} onChange={(e) => { setEndpoint(e.target.value); setHistory([]); setLast(null); }}>
                {deployed.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.routes.map((r) => `${r.model_name} v${r.version} ${r.traffic_percent}%`).join(", ")})</option>)}
              </select></Field></div>
            <Button variant="secondary" onClick={() => { setHistory([]); setLast(null); }}>New chat</Button>
          </div>
          {!deployed.length && <p className="text-sm text-muted">Deploy a version on the Endpoints page first.</p>}
          <div className="h-96 space-y-3 overflow-y-auto rounded-md bg-ground p-3 text-sm" aria-live="polite">
            {history.map((m, i) => (
              <div key={i} className={m.role === "user" ? "ml-12 rounded-md bg-white p-2.5" : "mr-12 rounded-md border border-line bg-white p-2.5"}>
                <p className="mb-1 text-xs font-medium text-muted">{m.role === "user" ? "You" : ep?.name ?? "Model"}</p>
                <p className="whitespace-pre-wrap">{m.content}</p>
              </div>
            ))}
            {busy && <p className="text-xs text-muted">Generating… (the first message loads the model, which can take a minute)</p>}
            {!history.length && !busy && <p className="text-muted">Ask the model something your training data covers, then the same on the base model, and compare.</p>}
          </div>
          <div className="mt-3 flex gap-2">
            <textarea aria-label="Message" rows={2} className={inputCls + " mt-0"} value={text} placeholder="Type a message; Enter sends, Shift+Enter adds a line"
              onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }} />
            <Button onClick={send} disabled={!chosen || busy || !text.trim()}>Send</Button>
          </div>
          {last && <p className="mt-2 text-xs text-muted">{last.usage.prompt_tokens} input and {last.usage.completion_tokens} output tokens, counted by the gateway
            {last.served_by && ` · ${last.served_by.base_model}${last.served_by.adapter ? " + your LoRA adapter" : ""} on ${last.served_by.device}, ${last.served_by.seconds}s`}
            {last.runtime && ` · served by ${last.runtime}`}.</p>}
        </Card>
        <div className="space-y-4">
          <Card>
            <h2 className="mb-3 text-sm font-semibold">Settings</h2>
            <div className="space-y-3">
              <Field label="System prompt" htmlFor="sys" hint="Optional instructions sent before the chat.">
                <textarea id="sys" rows={3} className={inputCls} value={system} onChange={(e) => setSystem(e.target.value)} /></Field>
              <Field label={`Temperature ${temperature}`} htmlFor="temp" hint="0 is deterministic; higher is more varied.">
                <input id="temp" type="range" min={0} max={1.5} step={0.1} value={temperature} onChange={(e) => setTemperature(Number(e.target.value))} className="w-full" /></Field>
              <Field label="Max reply tokens" htmlFor="maxt">
                <input id="maxt" type="number" min={16} max={2048} className={inputCls} value={maxTokens} onChange={(e) => setMaxTokens(Number(e.target.value))} /></Field>
            </div>
          </Card>
          <Card>
            <h2 className="text-sm font-semibold">Call it from code</h2>
            <pre className="mt-2 overflow-x-auto rounded-md bg-ink p-3 text-xs text-white">{`curl $GATEWAY_URL/chat/completions \\
  -H "Authorization: Bearer $API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "${ep?.model ?? "<project>/<endpoint>"}",
       "messages": [{"role": "user", "content": "Hello"}]}'`}</pre>
          </Card>
        </div>
      </div>
    </>
  );
}
