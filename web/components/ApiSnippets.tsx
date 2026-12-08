"use client";
// "Use the API" panel (A1.20): the same model through the OpenAI and the Anthropic formats. The key is never shown;
// the snippet reads it from an environment variable.
import { useState } from "react";
import { API_URL } from "@/lib/api";
import { Code, Tabs } from "@/components/ui";

export function ApiSnippets({ model }: { model: string }) {
  const [tab, setTab] = useState<"openai" | "anthropic" | "python">("openai");
  const base = `${API_URL}/v1/inference`;
  const openai = `curl ${base}/chat/completions \\
  -H "Authorization: Bearer $API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "${model}", "service_tier": "default",
       "messages": [{"role": "user", "content": "Hello"}]}'`;
  const anthropic = `curl ${base}/anthropic/v1/messages \\
  -H "x-api-key: $API_KEY" \\
  -H "anthropic-version: 2023-06-01" \\
  -H "Content-Type: application/json" \\
  -d '{"model": "${model}", "max_tokens": 256,
       "messages": [{"role": "user", "content": "Hello"}]}'`;
  const python = `from openai import OpenAI
client = OpenAI(base_url="${base}", api_key=os.environ["API_KEY"])
client.chat.completions.create(model="${model}", messages=[{"role": "user", "content": "Hello"}])`;
  return (
    <div>
      <Tabs value={tab} onChange={setTab} tabs={[{ key: "openai", label: "OpenAI format (curl)" },
        { key: "anthropic", label: "Anthropic format (curl)" }, { key: "python", label: "OpenAI SDK (Python)" }]} />
      <Code>{tab === "openai" ? openai : tab === "anthropic" ? anthropic : python}</Code>
      <p className="mt-2 text-xs text-muted">Create a key on the API keys page and export it as <code>API_KEY</code>. Prompts and replies pass through the gateway and are not stored.</p>
    </div>
  );
}
