// Loads the in-browser API (web/artifact/api) in Node: bundles it with esbuild into a temporary ES module and imports
// it. Node 20+ has fetch's Request, Response, Headers, FormData, Blob, ReadableStream and structuredClone built in.
import { createRequire } from "node:module";
import { mkdtemp, rm } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const apiDir = path.resolve(here, "..", "api");
const web = path.resolve(here, "..", "..");

function esbuild() {
  try { return createRequire(path.join(web, "package.json"))("esbuild"); } catch (e) {
    if (process.env.ESBUILD_MODULE_DIR) return createRequire(path.join(process.env.ESBUILD_MODULE_DIR, "x.js"))("esbuild");
    throw e;
  }
}

export async function loadApi() {
  const dir = await mkdtemp(path.join(os.tmpdir(), "artifact-api-"));
  const out = path.join(dir, "api.mjs");
  const entry = [
    `export { createApi, reconcile } from ${JSON.stringify(path.join(apiDir, "index.ts"))};`,
    `export * from ${JSON.stringify(path.join(apiDir, "seed.ts"))};`,
    `export { S, fresh, setState } from ${JSON.stringify(path.join(apiDir, "state.ts"))};`,
  ].join("\n");
  await esbuild().build({ stdin: { contents: entry, resolveDir: apiDir, loader: "ts" }, bundle: true, format: "esm", platform: "neutral",
    target: "node20", outfile: out, logLevel: "warning", mainFields: ["module", "main"] });
  const mod = await import(pathToFileURL(out).href);
  await rm(dir, { recursive: true, force: true });
  return mod;
}
