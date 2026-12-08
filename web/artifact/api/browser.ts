// Puts the in-browser API behind window.fetch: a request whose URL starts with the API's URL is answered here with a
// real Response (JSON, text, or a stream for server-sent events); any other request goes to the browser's fetch.
// The sample data is loaded once, before the first answer.
import { API_BASE } from "./adapters";
import { createApi } from "./index";
import { seedAll } from "./seed";
import { fresh, setState } from "./state";

type Api = ReturnType<typeof createApi>;
let api: Api | null = null;
let ready: Promise<void> | null = null;

function start(): Promise<void> {
  setState(fresh());
  const a = createApi();
  api = a;
  ready = seedAll(a.handle).catch((e) => { console.warn("in-browser API: sample data failed to load", e); });
  return ready;
}

async function bodyOf(init: RequestInit | undefined, req: Request | null): Promise<{ body: Uint8Array | null; form: FormData | null; type: string | null }> {
  const b = init?.body ?? null;
  if (b === null || b === undefined) {
    if (req && req.body) return { body: new Uint8Array(await req.arrayBuffer()), form: null, type: null };
    return { body: null, form: null, type: null };
  }
  if (typeof b === "string") return { body: new TextEncoder().encode(b), form: null, type: "text/plain;charset=UTF-8" };
  if (b instanceof FormData) return { body: null, form: b, type: "multipart/form-data" };
  if (b instanceof URLSearchParams) return { body: new TextEncoder().encode(b.toString()), form: null, type: "application/x-www-form-urlencoded;charset=UTF-8" };
  if (b instanceof Blob) return { body: new Uint8Array(await b.arrayBuffer()), form: null, type: b.type || null };
  if (b instanceof ArrayBuffer) return { body: new Uint8Array(b), form: null, type: null };
  if (ArrayBuffer.isView(b)) return { body: new Uint8Array(b.buffer, b.byteOffset, b.byteLength), form: null, type: null };
  return { body: new Uint8Array(await new Response(b as BodyInit).arrayBuffer()), form: null, type: null };
}

export async function answer(input: RequestInfo | URL, init?: RequestInit): Promise<Response> {
  if (!ready) start();
  await ready;
  const req = input instanceof Request ? input : null;
  const url = req ? req.url : String(input);
  const method = (init?.method ?? req?.method ?? "GET").toUpperCase();
  const headers = new Headers(req ? req.headers : undefined);
  new Headers(init?.headers).forEach((v, k) => headers.set(k, v));
  const { body, form, type } = await bodyOf(init, req);
  if (type && !headers.has("content-type")) headers.set("content-type", type);
  const signal = init?.signal ?? req?.signal;
  if (signal?.aborted) throw new DOMException("The operation was aborted.", "AbortError");
  const path = url.slice(API_BASE.length) || "/";
  const r = await api!.handle({ method, url: path, headers, body, form });
  const h = new Headers(r.headers ?? {});
  if (r.status === 204 || r.status === 304) return new Response(null, { status: r.status, headers: h });
  if (r.stream) {
    h.set("content-type", r.contentType ?? "text/event-stream; charset=utf-8");
    let stream = r.stream;
    if (signal) {
      const reader = stream.getReader();
      stream = new ReadableStream<Uint8Array>({
        start(ctl) { signal.addEventListener("abort", () => { reader.cancel().catch(() => undefined); try { ctl.error(new DOMException("The operation was aborted.", "AbortError")); } catch { /* closed */ } }); },
        async pull(ctl) { try { const { done, value } = await reader.read(); if (done) ctl.close(); else ctl.enqueue(value); } catch (e) { try { ctl.error(e); } catch { /* closed */ } } },
        cancel() { return reader.cancel(); },
      });
    }
    return new Response(stream, { status: r.status, headers: h });
  }
  if (r.text !== undefined) {
    h.set("content-type", r.contentType ?? "text/plain; charset=utf-8");
    return new Response(r.text, { status: r.status, headers: h });
  }
  h.set("content-type", "application/json");
  return new Response(JSON.stringify(r.body ?? null), { status: r.status, headers: h });
}

export function installApi() {
  const native = window.fetch.bind(window);
  window.fetch = (input: RequestInfo | URL, init?: RequestInit) => {
    const url = input instanceof Request ? input.url : String(input);
    if (url === API_BASE || url.startsWith(API_BASE + "/")) return answer(input, init);
    return native(input, init);
  };
  start();
}

// A fresh back end with the sample data again (used by the README's console snippet and by tests).
export function resetApi(): Promise<void> {
  return start();
}
(globalThis as Record<string, unknown>).__resetArtifactApi = resetApi;
