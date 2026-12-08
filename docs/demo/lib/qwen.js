// Runs Qwen2.5-0.5B-Instruct (ONNX, 8-bit weights, from onnx-community) in this browser with transformers.js 3.8.1.
// Every file comes from this page's own folder: the model is stored in 16 parts of 31 MB (the host's file limit)
// and joined again here. Nothing is sent anywhere; prompts and replies stay in the browser.
export const MODEL = "Qwen/Qwen2.5-0.5B-Instruct";
const PARTS = 16, TOTAL = 512096557;
const here = (p) => new URL(p, import.meta.url).href;
let ready = null;

async function joinParts(onProgress) {
  const blobs = [];
  let got = 0;
  for (let i = 0; i < PARTS; i++) {
    const res = await fetch(here(`../models/qwen/onnx/model_quantized.onnx.part${String(i).padStart(2, "0")}`));
    if (!res.ok) throw new Error(`model part ${i} failed to load (${res.status})`);
    const reader = res.body.getReader();
    const chunks = [];
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      chunks.push(value);
      got += value.length;
      onProgress?.(got, TOTAL);
    }
    blobs.push(new Blob(chunks));
  }
  return new Response(new Blob(blobs), { headers: { "content-length": String(TOTAL) } });
}

export function load(onProgress) {
  ready ??= (async () => {
    const { env, pipeline, TextStreamer } = await import("./transformers.min.js");
    env.allowRemoteModels = false;
    env.allowLocalModels = true;
    env.localModelPath = here("../models/");
    env.useBrowserCache = false;
    env.useCustomCache = true;
    env.customCache = {
      match: async (key) => (typeof key === "string" && key.includes("/models/qwen/onnx/model_quantized.onnx")) ? joinParts(onProgress) : undefined,
      put: async () => {},
    };
    env.backends.onnx.wasm.wasmPaths = here("./");
    env.backends.onnx.wasm.numThreads = 1;
    const gen = await pipeline("text-generation", "qwen", { dtype: "q8", device: "wasm" });
    return { gen, TextStreamer };
  })();
  ready.catch(() => { ready = null; });
  return ready;
}

// messages: [{role, content}]. onText gets each new piece of the reply as it is generated.
export async function chat(messages, { maxNewTokens = 160, temperature = 0, onText } = {}) {
  const { gen, TextStreamer } = await load();
  const tok = gen.tokenizer;
  const inputTokens = tok.apply_chat_template(messages, { add_generation_prompt: true, tokenize: true, return_tensor: false }).length;
  const streamer = new TextStreamer(tok, { skip_prompt: true, skip_special_tokens: true, callback_function: (t) => onText?.(t) });
  const t0 = performance.now();
  const out = await gen(messages, { max_new_tokens: maxNewTokens, do_sample: temperature > 0, temperature: temperature || undefined,
    top_p: temperature > 0 ? 0.9 : undefined, streamer });
  const reply = out[0].generated_text.at(-1).content.trim();
  const outputTokens = tok.encode(reply).length;
  return { reply, inputTokens, outputTokens, seconds: (performance.now() - t0) / 1000 };
}
