// Serving parity, in-browser side (docs/SERVING.md): the artifact's copy of the serving definition (deploy.ts
// `serving` and servingchart.ts) must give the same chart values, Argo CD Application and objects as the API's
// (api/app/products/deploy/manifests.py and chart.py), which scripts/check-serving-parity.sh and
// api/tests/test_serving_chart.py hold to `helm template`. scripts/check-serving-parity.sh runs this when node is found.
//
//   (cd api && .venv/bin/python -m tests.serving_scenarios --json) > /tmp/serving.json
//   node web/artifact/check/serving-parity.mjs /tmp/serving.json
import { createRequire } from "node:module";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { isDeepStrictEqual } from "node:util";
import os from "node:os";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const web = path.resolve(here, "..", "..");
const apiDir = path.join(web, "artifact", "api");
function esbuild() {
  try { return createRequire(path.join(web, "package.json"))("esbuild"); } catch (e) {
    if (process.env.ESBUILD_MODULE_DIR) return createRequire(path.join(process.env.ESBUILD_MODULE_DIR, "x.js"))("esbuild");
    throw e;
  }
}

const dir = await mkdtemp(path.join(os.tmpdir(), "serving-parity-"));
const out = path.join(dir, "serving.mjs");
const entry = [`export { serving } from ${JSON.stringify(path.join(apiDir, "deploy.ts"))};`,
  `export { render, DEFAULTS } from ${JSON.stringify(path.join(apiDir, "servingchart.ts"))};`].join("\n");
await esbuild().build({ stdin: { contents: entry, resolveDir: apiDir, loader: "ts" }, bundle: true, format: "esm", platform: "neutral",
  target: "node20", outfile: out, logLevel: "warning", mainFields: ["module", "main"] });
const TS = await import(pathToFileURL(out).href);
await rm(dir, { recursive: true, force: true });

const { defaults, cases } = JSON.parse(await readFile(process.argv[2], "utf8"));
let bad = 0;
const byKey = (objs) => Object.fromEntries(objs.map((o) => [`${o.kind}/${o.metadata.name}`, o]));
const same = (a, b) => isDeepStrictEqual(JSON.parse(JSON.stringify(a)), JSON.parse(JSON.stringify(b)));
if (!same(TS.DEFAULTS, defaults)) { bad++; console.log("DIFF chart defaults"); }
for (const [name, c] of Object.entries(cases)) {
  const py = c.serving;
  const problems = [];
  if (c.input) {
    const ts = TS.serving(c.input);
    for (const k of ["values", "application", "release", "pool", "chart_version", "vllm_version", "image"])
      if (!same(ts?.[k], py[k])) problems.push(k);
  }
  const ts = byKey(TS.render(py.release, py.namespace, py.values)), pyObjs = byKey(py.objects);
  problems.push(...[...new Set([...Object.keys(ts), ...Object.keys(pyObjs)])].filter((k) => !same(ts[k], pyObjs[k])));
  if (problems.length) { bad++; console.log(`DIFF ${name}: ${problems.join(", ")}`); } else console.log(`same ${name}: ${Object.keys(ts).length} objects`);
}
console.log(`serving-parity (artifact): ${bad} differences`);
process.exit(bad ? 1 : 0);
