// Runs Qwen2.5-0.5B-Instruct (ONNX, 8-bit weights, from onnx-community) in this browser with transformers.js 3.8.1,
// which loads from the jsDelivr CDN. The three small config files come from this page's folder. The large files,
// onnx/model_quantized.onnx (512 MB), tokenizer.json (7 MB) and the ONNX runtime's ort-wasm-simd-threaded.jsep.wasm
// (21 MB; a page may import scripts from the CDN but not fetch from it), are either picked by the viewer from their own
// disk (setFiles) or, where the page is served with them, read from beside the page (the model in 16 parts of 31 MB).
// Nothing is sent anywhere; prompts and replies stay in the browser.
export const MODEL = "Qwen/Qwen2.5-0.5B-Instruct";
const LIB = "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.8.1/dist/transformers.min.js";
const PARTS = 16, TOTAL = 512096557;
const here = (p) => new URL(p, import.meta.url).href;
let ready = null;
const picked = { model: null, tokenizer: null, wasm: null };
export const WASM = "ort-wasm-simd-threaded.jsep.wasm";
export const WASM_URL = LIB.replace("transformers.min.js", WASM);

// Files the viewer chose: the .onnx model, tokenizer.json and, where needed, the runtime's .wasm.
// Returns what is still missing.
export function setFiles(files, needWasm = true) {
  for (const f of files) {
    if (f.name.endsWith(".onnx")) picked.model = f;
    else if (f.name.endsWith("tokenizer.json")) picked.tokenizer = f;
    else if (f.name.endsWith(".wasm")) picked.wasm = f;
  }
  return [!picked.model && "model_quantized.onnx", !picked.tokenizer && "tokenizer.json",
    needWasm && !picked.wasm && WASM].filter(Boolean);
}

async function joinParts(onProgress) {
  const blobs = [];
  let got = 0;
  for (let i = 0; i < PARTS; i++) {
    const res = await fetch(here(`../models/qwen/onnx/model_quantized.onnx.part${String(i).padStart(2, "0")}`));
    if (!res.ok) throw new Error("choose the downloaded model file first");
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

const fileResponse = (f) => new Response(f, { headers: { "content-length": String(f.size) } });

export function load(onProgress) {
  ready ??= (async () => {
    const { env, pipeline, TextStreamer } = await import(LIB);
    env.allowRemoteModels = false;
    env.allowLocalModels = true;
    env.localModelPath = here("../models/");
    env.useBrowserCache = false;
    env.useCustomCache = true;
    env.customCache = {
      match: async (key) => {
        if (typeof key !== "string" || !key.includes("/models/qwen/")) return undefined;
        if (key.endsWith("onnx/model_quantized.onnx")) return picked.model ? fileResponse(picked.model) : joinParts(onProgress);
        if (key.endsWith("/tokenizer.json") && picked.tokenizer) return fileResponse(picked.tokenizer);
        return undefined;
      },
      put: async () => {},
    };
    env.backends.onnx.wasm.numThreads = 1;
    if (picked.wasm) env.backends.onnx.wasm.wasmBinary = await picked.wasm.arrayBuffer();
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
