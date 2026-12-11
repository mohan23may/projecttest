"use client";
// Playground: chat with any model the project can reach (serverless models, its deployments and `route/<name>`
// routes) through the gateway's OpenAI-compatible data plane, streamed, with tokens and latency per reply; "View code"
// for the current settings; and Compare, the same prompt to two models side by side. The data plane takes an API key:
// it is kept in this page's memory only (never in storage), and prompts and replies are never stored.
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { api, ApiError, ApiKey, Endpoint, Page, qs } from "@/lib/api";
import { ApiFormat, chat, ChatMessage, ChatResult, codeFor, TokenLogprob, CodeLang, ms } from "@/lib/gateway";
import { RoutingRule, send, ServerlessModel } from "@/lib/platform";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Hub } from "@/components/Hub";
import { Button, CodeBlock, Field, inputCls, Panel, Segmented, SideSheet, TextLink } from "@/components/ui";
import { Icon } from "@/components/icons";
import { FORMATS, LANGS } from "@/components/gateway/Connect";

export default function PlaygroundHub() {
  return <Hub href="/playground" screens={{ chat: ChatTab, compare: CompareTab }} />;
}

// ---- shared state: the key lives in module memory, so it survives switching tabs but not a reload.
let memoryKey = "";
function useKey() {
  const [key, setKeyState] = useState(memoryKey);
  const setKey = (k: string) => { memoryKey = k; setKeyState(k); };
  return [key, setKey] as const;
}

// Sampling goes to the engine as given (vLLM v0.35.0 bounds: temperature 0-2, top_p in (0, 1]); logprobs and
// reasoning effort are vLLM request fields the gateway passes through.
type Settings = { system: string; temperature: number; max_tokens: number; top_p: number; service_tier: string; stream: boolean;
  logprobs: boolean; top_logprobs: number; reasoning_effort: string };
const DEFAULTS: Settings = { system: "", temperature: 0.7, max_tokens: 512, top_p: 1, service_tier: "standard", stream: true,
  logprobs: false, top_logprobs: 3, reasoning_effort: "" };
// The request body the sliders and switches make (also what "View code" shows).
const sampling = (s: Settings): Record<string, unknown> => ({ temperature: s.temperature, top_p: s.top_p, max_tokens: s.max_tokens,
  service_tier: s.service_tier, stream: s.stream, ...(s.logprobs ? { logprobs: true, top_logprobs: s.top_logprobs } : {}),
  ...(s.reasoning_effort ? { reasoning_effort: s.reasoning_effort } : {}) });
let memorySettings: Settings = DEFAULTS;

function useModels() {
  const { project } = useProject();
  const serverless = useLoad(() => api<{ items: ServerlessModel[] }>("/v1/inference/serverless/models"), []);
  const eps = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${qs({ project_id: project.id })}`).catch(() => null), [project.id]);
  const routes = useLoad(() => api<{ items: RoutingRule[] }>(`/v1/inference/routes${qs({ project_id: project.id })}`).catch(() => null), [project.id]);
  const groups: { label: string; items: { id: string; note: string }[] }[] = [
    { label: "Serverless", items: (serverless.data?.items ?? []).filter((m) => m.type === "chat")
      .map((m) => ({ id: m.model, note: `$${m.prices_per_million_tokens.input} / $${m.prices_per_million_tokens.output} per 1M` })) },
    { label: "Your deployments", items: (eps.data?.items ?? []).filter((e) => e.status !== "deleted" && e.routes.length)
      .map((e) => ({ id: e.model, note: `${e.type} · ${e.routes.map((r) => `${r.model_name} v${r.version}`).join(", ")}` })) },
    { label: "Routes", items: (routes.data?.items ?? []).map((r) => ({ id: r.model, note: `${r.rules.length} rule${r.rules.length === 1 ? "" : "s"} · fallback ${r.default.length}` })) },
  ];
  return { groups, all: groups.flatMap((g) => g.items), loading: serverless.loading };
}

function ModelSelect({ value, onChange, id, groups }: { value: string; onChange: (v: string) => void; id: string; groups: ReturnType<typeof useModels>["groups"] }) {
  const known = groups.some((g) => g.items.some((i) => i.id === value));
  return (
    <select id={id} className={`${inputCls} font-mono text-xs`} value={value} onChange={(e) => onChange(e.target.value)}>
      {!known && value && <option value={value}>{value}</option>}
      {groups.filter((g) => g.items.length).map((g) => <optgroup key={g.label} label={g.label}>
        {g.items.map((i) => <option key={i.id} value={i.id}>{i.id}</option>)}</optgroup>)}
    </select>
  );
}

function KeyBox({ apiKey, setKey }: { apiKey: string; setKey: (k: string) => void }) {
  const { project, can } = useProject();
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const create = async () => {
    setBusy(true);
    try {
      const k = await api<ApiKey & { secret: string }>(`/v1/api-keys${qs({ project_id: project.id })}`, send("POST", { name: `playground-${new Date().toISOString().slice(0, 10)}`, scopes: ["inference"] }));
      setKey(k.secret); setErr(null);
    } catch (e) { setErr((e as ApiError).message); }
    setBusy(false);
  };
  if (apiKey) return (
    <div className="flex items-center gap-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs">
      <Icon name="key" size={14} className="text-emerald-700" />
      <span className="flex-1 truncate text-emerald-900"><code>sk-…{apiKey.slice(-4)}</code> · this tab only</span>
      <button type="button" onClick={() => setKey("")} className="font-medium text-emerald-800 hover:underline">Forget</button>
    </div>
  );
  return (
    <div className="rounded-lg border border-amber-200 bg-amber-50/60 p-3">
      <p className="text-xs font-medium text-amber-900">The playground calls the gateway with an API key</p>
      <form className="mt-2 flex gap-2" onSubmit={(e) => { e.preventDefault(); if (draft) { setKey(draft.trim()); setDraft(""); } }}>
        <label htmlFor="pg-key" className="sr-only">API key</label>
        <input id="pg-key" type="password" autoComplete="off" value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="sk-…" className={`${inputCls} mt-0 h-8`} />
        <Button type="submit" disabled={!draft} variant="secondary">Use</Button>
      </form>
      {can(["inference", "serverless"], "use") && <button type="button" onClick={create} disabled={busy} className="mt-2 text-xs font-medium text-accent hover:underline disabled:opacity-50">
        {busy ? "Creating…" : "Or create a playground key"}</button>}
      {err && <p className="mt-1 text-xs text-red-700">{err}</p>}
      <p className="mt-2 text-2xs leading-4 text-muted">Kept in this page&apos;s memory only; a reload forgets it.</p>
    </div>
  );
}

function SettingsForm({ s, set, compact }: { s: Settings; set: (s: Settings) => void; compact?: boolean }) {
  return (
    <div className="space-y-4">
      {!compact && <Field label="System prompt" htmlFor="pg-sys">
        <textarea id="pg-sys" rows={4} value={s.system} onChange={(e) => set({ ...s, system: e.target.value })} placeholder="You are a helpful assistant."
          className="mt-2 block w-full resize-y rounded-lg border border-line bg-white px-3 py-2 text-sm shadow-sm focus:border-accent focus:outline-none focus:ring-2 focus:ring-accent/20" /></Field>}
      <Slider id="pg-temp" label="Temperature" value={s.temperature} min={0} max={2} step={0.1} onChange={(v) => set({ ...s, temperature: v })} />
      <Slider id="pg-topp" label="Top P" value={s.top_p} min={0.05} max={1} step={0.05} onChange={(v) => set({ ...s, top_p: v })} />
      <Slider id="pg-max" label="Max tokens" value={s.max_tokens} min={16} max={4096} step={16} onChange={(v) => set({ ...s, max_tokens: v })} />
      <Field label="Service tier" htmlFor="pg-tier">
        <select id="pg-tier" className={inputCls} value={s.service_tier} onChange={(e) => set({ ...s, service_tier: e.target.value })}>
          <option value="priority">Priority · × 1.5, shed last</option><option value="standard">Standard · × 1</option><option value="background">Background · × 0.25, shed early</option>
        </select></Field>
      <label className="flex items-center justify-between text-sm font-medium text-ink">Stream the reply
        <input type="checkbox" checked={s.stream} onChange={(e) => set({ ...s, stream: e.target.checked })} className="h-4 w-4 accent-[var(--color-accent)]" /></label>
      {!compact && <>
        <label className="flex items-center justify-between text-sm font-medium text-ink">Show token log probabilities
          <input data-testid="pg-logprobs" type="checkbox" checked={s.logprobs} onChange={(e) => set({ ...s, logprobs: e.target.checked })} className="h-4 w-4 accent-[var(--color-accent)]" /></label>
        {s.logprobs && <Slider id="pg-toplp" label="Alternatives per token" value={s.top_logprobs} min={0} max={20} step={1} onChange={(v) => set({ ...s, top_logprobs: v })} />}
        <Field label="Reasoning effort" htmlFor="pg-effort" hint="For reasoning models (gpt-oss, Nemotron 3); others ignore it.">
          <select id="pg-effort" data-testid="pg-effort" className={inputCls} value={s.reasoning_effort} onChange={(e) => set({ ...s, reasoning_effort: e.target.value })}>
            <option value="">Model default</option><option value="low">Low</option><option value="medium">Medium</option><option value="high">High</option>
          </select></Field>
      </>}
    </div>
  );
}

function Slider({ id, label, value, min, max, step, onChange }: { id: string; label: string; value: number; min: number; max: number; step: number; onChange: (v: number) => void }) {
  return (
    <div>
      <div className="flex items-center justify-between"><label htmlFor={id} className="text-sm font-medium text-ink">{label}</label>
        <input aria-label={`${label} value`} type="number" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))}
          className="h-6 w-16 rounded-md border border-line px-1.5 text-right text-xs tabular" /></div>
      <input id={id} type="range" min={min} max={max} step={step} value={value} onChange={(e) => onChange(Number(e.target.value))} className="mt-2 w-full accent-[var(--color-accent)]" />
    </div>
  );
}

// The model's reasoning (vLLM's `reasoning` field), collapsed by default.
function Reasoning({ text }: { text: string }) {
  return (
    <details data-testid="pg-reasoning" className="mt-2 rounded-lg border border-line bg-white px-3 py-2 text-xs text-body">
      <summary className="cursor-pointer font-medium text-ink">Reasoning</summary>
      <p className="mt-2 whitespace-pre-wrap leading-5">{text}</p>
    </details>
  );
}

// Each output token tinted by its probability; hover shows the alternatives the engine considered.
function Logprobs({ items }: { items: TokenLogprob[] }) {
  return (
    <div data-testid="pg-logprob-tokens" className="mt-2 flex flex-wrap gap-1 rounded-lg border border-line bg-white p-2 font-mono text-2xs" aria-label="Token log probabilities">
      {items.map((t, i) => {
        const p = Math.exp(t.logprob);
        const tone = p >= 0.75 ? "bg-emerald-50 text-emerald-900" : p >= 0.4 ? "bg-amber-50 text-amber-900" : "bg-red-50 text-red-900";
        const alts = (t.top_logprobs ?? []).map((a) => `${JSON.stringify(a.token)} ${(Math.exp(a.logprob) * 100).toFixed(1)}%`).join("\n");
        return <span key={i} className={`rounded px-1 py-0.5 ${tone}`} title={`${(p * 100).toFixed(1)}%${alts ? `\n${alts}` : ""}`}>{t.token}</span>;
      })}
    </div>
  );
}

function Metrics({ r }: { r: ChatResult }) {
  const u = r.usage;
  const cached = u?.prompt_tokens_details?.cached_tokens ?? 0;
  const ttft = r.timing?.ttft_ms ?? r.measured.ttft_ms;
  const total = r.timing?.latency_ms ?? r.measured.latency_ms;
  const tps = u && total ? (u.completion_tokens / (total / 1000)) : null;
  const items = [
    u && `${u.prompt_tokens} in${cached ? ` (${cached} cached)` : ""}`, u && `${u.completion_tokens} out`,
    ttft !== null && ttft !== undefined && `TTFT ${ms(ttft)}`, `${ms(total)} total`, tps && `${Math.round(tps)} tok/s`,
    r.service_tier, r.route && typeof r.route === "object" && "served_by" in (r.route as object) && `via ${(r.route as { served_by: string }).served_by}`,
  ].filter(Boolean) as string[];
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-2xs text-muted tabular" title={r.timing ? "Timings reported by the gateway" : "Timings measured in this browser"}>
      {items.map((t, i) => <span key={i} className="flex items-center gap-1">{i > 0 && <span aria-hidden className="h-1 w-1 rounded-full bg-slate-300" />}{t}</span>)}
    </div>
  );
}

type Turn = { role: "user" | "assistant"; content: string; result?: ChatResult; error?: { code: string; message: string }; model?: string };
const SUGGESTIONS = ["Summarise the benefits of LoRA fine-tuning in three bullet points.", "Write a polite reply to a customer whose card was declined abroad.",
  "Explain prompt caching to a product manager.", "Return a JSON object with three test questions for a banking assistant."];

function ChatTab() {
  const { project } = useProject();
  const params = useSearchParams();
  const { groups, all } = useModels();
  const [apiKey, setKey] = useKey();
  const [model, setModel] = useState(params.get("model") ?? "");
  const [s, setS] = useState<Settings>(memorySettings);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState(false);
  const abort = useRef<AbortController | null>(null);
  const scroller = useRef<HTMLDivElement>(null);
  const chosen = model || all[0]?.id || "";
  useEffect(() => { memorySettings = s; }, [s]);
  useEffect(() => { scroller.current?.scrollTo(0, scroller.current.scrollHeight); }, [turns]);

  const sendMsg = async (prompt = text) => {
    if (!prompt.trim() || !apiKey || !chosen) return;
    const history: Turn[] = [...turns.filter((t) => !t.error), { role: "user", content: prompt }];
    setTurns([...history, { role: "assistant", content: "", model: chosen }]); setText(""); setBusy(true);
    const messages: ChatMessage[] = [...(s.system ? [{ role: "system" as const, content: s.system }] : []), ...history.map((t) => ({ role: t.role, content: t.content }))];
    abort.current = new AbortController();
    try {
      const r = await chat(apiKey, { model: chosen, messages, ...sampling(s) },
        (partial) => setTurns([...history, { role: "assistant", content: partial, model: chosen }]), abort.current.signal);
      setTurns([...history, { role: "assistant", content: r.content, result: r, model: chosen }]);
    } catch (e) {
      const err = e as ApiError;
      setTurns([...history, { role: "assistant", content: "", model: chosen, error: { code: err.code ?? "error", message: err.message } }]);
    }
    setBusy(false);
  };
  const lastPrompt = [...turns].reverse().find((t) => t.role === "user")?.content;

  return (
    <div className="grid items-start gap-5 xl:grid-cols-[300px_minmax(0,1fr)]">
      <aside className="space-y-4 xl:sticky xl:top-20">
        <Panel title="Model">
          <div className="space-y-4">
            <KeyBox apiKey={apiKey} setKey={setKey} />
            <Field label="Model" htmlFor="pg-model" hint={all.find((m) => m.id === chosen)?.note}>
              <ModelSelect id="pg-model" value={chosen} onChange={(v) => { setModel(v); }} groups={groups} /></Field>
          </div>
        </Panel>
        <Panel title="Parameters" actions={<button type="button" onClick={() => setS(DEFAULTS)} className="text-xs font-medium text-muted hover:text-ink">Reset</button>}>
          <SettingsForm s={s} set={setS} />
        </Panel>
      </aside>

      <section className="flex h-[calc(100vh-15rem)] min-h-[560px] min-w-0 flex-col rounded-lg border border-line bg-white">
        <header className="flex items-center justify-between gap-3 border-b border-line px-5 py-3">
          <div className="flex min-w-0 items-center gap-2">
            <span className="grid h-7 w-7 place-items-center rounded-lg bg-accent-soft text-accent"><Icon name="sparkles" size={15} /></span>
            <code className="truncate text-sm font-semibold text-ink">{chosen || "Choose a model"}</code>
            <span className="rounded-md bg-slate-100 px-1.5 py-0.5 text-2xs font-medium text-slate-700">{s.service_tier}</span>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="secondary" icon="external" onClick={() => setCode(true)}>View code</Button>
            <Button variant="ghost" onClick={() => { abort.current?.abort(); setTurns([]); }} disabled={!turns.length}>Clear</Button>
          </div>
        </header>
        <div ref={scroller} className="flex-1 space-y-5 overflow-y-auto px-6 py-5" aria-live="polite">
          {!turns.length && (
            <div className="mx-auto flex h-full max-w-xl flex-col items-center justify-center text-center">
              <Icon name="playground" size={24} className="text-slate-400" />
              <h2 className="mt-4 text-lg font-semibold">Chat with {chosen || "a model"}</h2>
              <p className="mt-1 text-sm text-muted">Requests go through the gateway. Nothing is stored.</p>
              <div className="mt-5 grid w-full gap-2 sm:grid-cols-2">
                {SUGGESTIONS.map((q) => <button key={q} type="button" disabled={!apiKey} onClick={() => sendMsg(q)}
                  className="rounded-md border border-line bg-white px-3 py-2 text-left text-xs text-body hover:border-accent/40 hover:bg-subtle disabled:opacity-50">{q}</button>)}
              </div>
            </div>
          )}
          {turns.map((t, i) => t.role === "user" ? (
            <div key={i} className="flex justify-end"><div className="max-w-[75%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-accent px-4 py-2.5 text-sm leading-6 text-white">{t.content}</div></div>
          ) : (
            <div key={i} className="flex gap-3">
              <span className="mt-1 grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-slate-900 text-white"><Icon name="sparkles" size={14} /></span>
              <div className="min-w-0 max-w-[85%]">
                <p className="mb-1 font-mono text-2xs text-muted">{t.model}</p>
                {t.error ? <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-900"><code className="font-semibold">{t.error.code}</code> · {t.error.message}</div>
                  : <div className="whitespace-pre-wrap rounded-2xl rounded-tl-md bg-slate-50 px-4 py-2.5 text-sm leading-6 text-ink ring-1 ring-line">{t.content || <span className="inline-flex gap-1 py-1">{[0, 1, 2].map((k) => <span key={k} className="h-1.5 w-1.5 animate-pulse rounded-full bg-slate-400" style={{ animationDelay: `${k * 150}ms` }} />)}</span>}</div>}
                {t.result?.reasoning && <Reasoning text={t.result.reasoning} />}
                {t.result?.logprobs && <Logprobs items={t.result.logprobs} />}
                {t.result && <Metrics r={t.result} />}
              </div>
            </div>
          ))}
        </div>
        <form className="border-t border-line p-3" onSubmit={(e) => { e.preventDefault(); sendMsg(); }}>
          <div className="flex items-end gap-2 rounded-lg border border-line bg-white p-2 shadow-sm focus-within:border-accent focus-within:ring-2 focus-within:ring-accent/20">
            <label htmlFor="pg-msg" className="sr-only">Message</label>
            <textarea id="pg-msg" rows={2} value={text} onChange={(e) => setText(e.target.value)} disabled={!apiKey}
              onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMsg(); } }}
              placeholder={apiKey ? "Send a message. Enter sends, Shift+Enter adds a line." : "Add an API key on the left to start chatting."}
              className="max-h-40 flex-1 resize-none bg-transparent px-2 py-1 text-sm outline-none disabled:cursor-not-allowed" />
            {busy ? <Button variant="secondary" onClick={() => abort.current?.abort()}>Stop</Button>
              : <Button type="submit" disabled={!apiKey || !text.trim() || !chosen} icon="arrowRight">Send</Button>}
          </div>
          <p className="mt-2 px-1 text-2xs text-muted">Prompts and replies are not stored, here or in the gateway. Usage is metered as tokens on <TextLink href={`/p/${project.id}/usage`}>Usage and billing</TextLink>.</p>
        </form>
      </section>
      {code && <CodeSheet onClose={() => setCode(false)} model={chosen} s={s} prompt={lastPrompt} />}
    </div>
  );
}

function CodeSheet({ onClose, model, s, prompt }: { onClose: () => void; model: string; s: Settings; prompt?: string }) {
  const [lang, setLang] = useState<CodeLang>("python");
  const [format, setFormat] = useState<ApiFormat>("openai");
  return (
    <SideSheet title="View code" subtitle="The request the playground sends, with the current model and parameters. Read the key from API_KEY." width="w-[min(720px,100vw)]" onClose={onClose}>
      <div className="mb-3 flex flex-wrap gap-2"><Segmented label="API format" value={format} onChange={setFormat} options={FORMATS} /><Segmented label="Language" value={lang} onChange={setLang} options={LANGS} /></div>
      <CodeBlock code={codeFor(lang, format, { model, system: s.system || undefined, prompt: prompt ?? "Hello", temperature: s.temperature, top_p: s.top_p,
        max_tokens: s.max_tokens, service_tier: s.service_tier, stream: format === "openai" && s.stream })} />
      <p className="mt-3 text-xs text-muted">{format === "anthropic" ? "The Anthropic Messages endpoint does not stream; use the OpenAI format to stream." : "With stream set, replies arrive as server-sent events, with usage in the last chunk."}</p>
    </SideSheet>
  );
}

type Side = { text: string; result?: ChatResult; error?: { code: string; message: string }; busy: boolean };

function CompareTab() {
  const params = useSearchParams();
  const { groups, all } = useModels();
  const [apiKey, setKey] = useKey();
  const [a, setA] = useState(params.get("model") ?? "");
  const [b, setB] = useState("");
  const [s, setS] = useState<Settings>(memorySettings);
  const [prompt, setPrompt] = useState("");
  const [out, setOut] = useState<[Side, Side]>([{ text: "", busy: false }, { text: "", busy: false }]);
  const left = a || all[0]?.id || "";
  const right = b || all.find((m) => m.id !== left)?.id || "";
  useEffect(() => { memorySettings = s; }, [s]);

  const run = async () => {
    if (!apiKey || !prompt.trim()) return;
    const messages: ChatMessage[] = [...(s.system ? [{ role: "system" as const, content: s.system }] : []), { role: "user", content: prompt }];
    const state: [Side, Side] = [{ text: "", busy: true }, { text: "", busy: true }];
    setOut([...state] as [Side, Side]);
    const go = async (i: 0 | 1, model: string) => {
      try {
        const r = await chat(apiKey, { model, messages, ...sampling(s) },
          (t) => { state[i] = { ...state[i], text: t }; setOut([...state] as [Side, Side]); });
        state[i] = { text: r.content, result: r, busy: false };
      } catch (e) { const err = e as ApiError; state[i] = { text: "", busy: false, error: { code: err.code, message: err.message } }; }
      setOut([...state] as [Side, Side]);
    };
    await Promise.all([go(0, left), go(1, right)]);
  };
  const lat = out.map((o) => o.result ? (o.result.timing?.latency_ms ?? o.result.measured.latency_ms) : null);
  const faster = lat[0] !== null && lat[1] !== null ? (lat[0]! <= lat[1]! ? 0 : 1) : null;

  return (
    <div className="space-y-4">
      <div className="grid items-start gap-4 xl:grid-cols-[300px_minmax(0,1fr)]">
        <Panel title="Settings">
          <div className="space-y-4"><KeyBox apiKey={apiKey} setKey={setKey} /><SettingsForm s={s} set={setS} compact /></div>
        </Panel>
        <div className="min-w-0 space-y-4">
          <form className="rounded-lg border border-line bg-white p-4" onSubmit={(e) => { e.preventDefault(); run(); }}>
            <div className="grid gap-3 md:grid-cols-2">
              <Field label="System prompt" htmlFor="cmp-sys"><input id="cmp-sys" className={inputCls} value={s.system} onChange={(e) => setS({ ...s, system: e.target.value })} placeholder="Optional" /></Field>
              <Field label="Prompt" htmlFor="cmp-p"><input id="cmp-p" className={inputCls} value={prompt} onChange={(e) => setPrompt(e.target.value)} placeholder="Ask both models the same thing" disabled={!apiKey} /></Field>
            </div>
            <div className="mt-3 flex items-center justify-between gap-3">
              <p className="text-xs text-muted">Both requests are sent at once through the gateway, with the same parameters and service tier.</p>
              <Button type="submit" icon="arrowRight" disabled={!apiKey || !prompt.trim() || out.some((o) => o.busy)}>Run both</Button>
            </div>
          </form>
          <div className="grid gap-4 lg:grid-cols-2">
            {([[left, setA, "cmp-a"], [right, setB, "cmp-b"]] as const).map(([m, setM, id], i) => {
              const o = out[i];
              return (
                <section key={id} className={`flex min-h-[420px] min-w-0 flex-col rounded-lg border bg-white ${faster === i ? "border-emerald-300" : "border-line"}`}>
                  <header className="flex items-center gap-2 border-b border-line px-4 py-3">
                    <span className="grid h-6 w-6 shrink-0 place-items-center rounded-md bg-slate-900 text-2xs font-bold text-white">{i ? "B" : "A"}</span>
                    <label htmlFor={id} className="sr-only">Model {i ? "B" : "A"}</label>
                    <div className="min-w-0 flex-1 [&_select]:mt-0"><ModelSelect id={id} value={m} onChange={setM} groups={groups} /></div>
                    {faster === i && <span className="whitespace-nowrap rounded-full bg-emerald-50 px-2 py-0.5 text-2xs font-medium text-emerald-800 ring-1 ring-emerald-600/15">Faster</span>}
                  </header>
                  <div className="flex-1 px-4 py-3">
                    {o.error ? <div className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-900"><code className="font-semibold">{o.error.code}</code> · {o.error.message}</div>
                      : o.text ? <p className="whitespace-pre-wrap text-sm leading-6 text-ink">{o.text}</p>
                      : o.busy ? <p className="text-sm text-muted">Waiting for the first token…</p>
                      : <p className="text-sm text-muted">The reply appears here.</p>}
                  </div>
                  {o.result && <footer className="grid grid-cols-4 divide-x divide-line border-t border-line text-center">
                    {[["Input", String(o.result.usage?.prompt_tokens ?? "–")], ["Output", String(o.result.usage?.completion_tokens ?? "–")],
                      ["TTFT", ms(o.result.timing?.ttft_ms ?? o.result.measured.ttft_ms)], ["Total", ms(o.result.timing?.latency_ms ?? o.result.measured.latency_ms)]].map(([l, v]) => (
                      <div key={l} className="px-2 py-2.5"><p className="text-2xs text-muted">{l}</p><p className="text-base font-semibold text-ink tabular">{v}</p></div>))}
                  </footer>}
                </section>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
