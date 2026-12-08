"use client";
import { useState } from "react";
import { api, Endpoint, Page, qs } from "@/lib/api";
import { useProject } from "@/lib/project";
import { useLoad } from "@/lib/useLoad";
import { Button, Card, ErrorBox, PageHeader } from "@/components/ui";

type Reply = { choices: { message: { content: string } }[]; usage: { prompt_tokens: number; completion_tokens: number } };

export default function Playground() {
  const { project } = useProject();
  const eps = useLoad(() => api<Page<Endpoint>>(`/v1/endpoints${qs({ project_id: project.id })}`), [project.id]);
  const [endpoint, setEndpoint] = useState("");
  const [text, setText] = useState("Hello! What can you help me with?");
  const [reply, setReply] = useState<Reply | null>(null);
  const [err, setErr] = useState<unknown>(null);
  const deployed = (eps.data?.items ?? []).filter((e) => e.routes.length);
  const chosen = endpoint || deployed[0]?.id || "";
  const send = async () => {
    try {
      setReply(await api<Reply>(`/v1/playground/chat${qs({ project_id: project.id })}`, { method: "POST",
        body: JSON.stringify({ endpoint_id: chosen, messages: [{ role: "user", content: text }] }) }));
      setErr(null);
    } catch (e) { setErr(e); }
  };
  const model = deployed.find((e) => e.id === chosen)?.model;
  return (
    <>
      <PageHeader title="Playground" subtitle="One request through the gateway. The console proxies it and stores nothing." />
      <ErrorBox error={eps.error || err} />
      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <label className="block text-sm font-medium" htmlFor="ep">Endpoint</label>
          <select id="ep" className="mt-1 w-full rounded-md border border-line px-2 py-1.5 text-sm" value={chosen} onChange={(e) => setEndpoint(e.target.value)}>
            {deployed.map((e) => <option key={e.id} value={e.id}>{e.name} ({e.routes.map((r) => `${r.model_name} ${r.traffic_percent}%`).join(", ")})</option>)}
          </select>
          <label className="mt-4 block text-sm font-medium" htmlFor="msg">Message</label>
          <textarea id="msg" rows={4} className="mt-1 w-full rounded-md border border-line px-2 py-1.5 text-sm" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="mt-3"><Button onClick={send} disabled={!chosen}>Send</Button></div>
          {reply && <div className="mt-4 rounded-md bg-ground p-3 text-sm">
            <p>{reply.choices[0].message.content}</p>
            <p className="mt-2 text-xs text-muted">{reply.usage.prompt_tokens} input and {reply.usage.completion_tokens} output tokens, counted by the gateway.</p>
          </div>}
        </Card>
        <Card>
          <h2 className="text-sm font-semibold">Call it from code</h2>
          <pre className="mt-2 overflow-x-auto rounded-md bg-ink p-3 text-xs text-white">{`curl $GATEWAY_URL/chat/completions \\
  -H "Authorization: Bearer $API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "${model ?? "<project>/<endpoint>"}",
       "messages": [{"role": "user", "content": "Hello"}]}'`}</pre>
        </Card>
      </div>
    </>
  );
}
