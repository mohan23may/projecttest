// Builds the static, self-contained console for a claude.ai artifact: web/artifact/dist/{index.html,app.js,app.css}.
// Usage (from web/): npm run build:artifact
//
// - The console pages are bundled unchanged with esbuild; next/link and next/navigation resolve to small shims over an
//   in-memory router (src/shims), and a route table (src/routes.tsx) stands in for the app router.
// - A few build-time rewrites apply to the console sources only: the product name, Web Storage (which throws in a
//   sandboxed frame), window.location.reload() (which would lose the in-memory API) and file downloads (refused).
// - The API runs in the page (api/), behind window.fetch.
// - The CSS is Tailwind 4 over app/globals.css, through the project's own PostCSS plugin.
import { createRequire } from "node:module";
import { mkdir, readdir, readFile, rm, stat, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const web = path.resolve(here, "..");
const dist = path.join(here, "dist");
const require = createRequire(path.join(web, "package.json"));

function load(name) {
  try { return require(name); } catch (e) {
    // Fallback for a checkout whose node_modules lacks the package: ESBUILD_MODULE_DIR=<dir containing node_modules>.
    if (process.env.ESBUILD_MODULE_DIR) return createRequire(path.join(process.env.ESBUILD_MODULE_DIR, "x.js"))(name);
    throw e;
  }
}
const esbuild = load("esbuild");

export const API_URL = "https://api.cloud.example";       // fake host: never reached, the page answers it
export const PRODUCT = "AI Cloud console";
const TITLE = PRODUCT;
const DESCRIPTION = "A demo of a GPU cloud and AI platform console. It has screens for bare metal servers, managed " +
  "Kubernetes and Slurm clusters, GPU instances, model fine-tuning and evaluation, inference endpoints and a playground, " +
  "and usage and billing. Every back-end system is simulated in the browser, so all data is sample data.";

const SRC_DIRS = ["app", "lib", "components"].map((d) => path.join(web, d) + path.sep);
const storageModule = path.join(here, "src", "storage.ts");
const downloadModule = path.join(here, "src", "download.tsx");
const simNoteModule = path.join(here, "src", "SimNote.tsx");

// The sample organisation in the artifact is Harbour Bank (the console sources still name the older sample data).
const SAMPLE = [
  [/Acme Health/g, "Harbour Bank"],
  [/@acme\.test/g, "@harbourbank.test"],
  ["Refunds are paid within 14 days of a cancelled appointment. Contact the clinic to change an appointment up to 24 hours before it starts.",
    "International transfers arrive within 1 to 3 business days. A card can be locked at any time in the app; to report a lost or stolen card, call 1800 000 000."],
  ["How long do refunds take?", "How long does an international transfer take?"],
  ["Summarise our refund policy.", "Summarise our card fees."],
  [" (contract billing; after the demo script)", " (contract billing)"],
];

function rebrand(s) {
  s = s.replace(/Sharon AI Cloud console/g, PRODUCT).replace(/Sharon AI Cloud/g, PRODUCT)
    .replace(/Sharon AI/g, PRODUCT).replace(/Sharon/g, PRODUCT);
  for (const [from, to] of SAMPLE) s = s.replaceAll(from, to);
  return s;
}

function addImports(src, lines) {
  const m = src.match(/^(\s*["']use client["'];?\s*\n)/);
  return m ? m[1] + lines.join("\n") + "\n" + src.slice(m[1].length) : lines.join("\n") + "\n" + src;
}

function must(src, from, to, file) {
  if (!src.includes(from)) throw new Error(`artifact build: expected text not found in ${file}: ${from}`);
  return src.replace(from, to);
}

function transform(file, src) {
  const rel = path.relative(web, file).split(path.sep).join("/");
  const imports = [];
  let out = rebrand(src);
  if (/window\.(localStorage|sessionStorage)/.test(out)) {
    out = out.replace(/window\.(localStorage|sessionStorage)/g, (_, n) => `__safeStorage("${n}")`);
    imports.push(`import { safeStorage as __safeStorage } from ${JSON.stringify(storageModule)};`);
  }
  out = out.replace(/window\.location\.reload\(\)/g, "(globalThis as any).__artifactReload()");
  if (rel === "lib/api.ts") {
    out = must(out, `  const url = URL.createObjectURL(await res.blob());
  const a = Object.assign(document.createElement("a"), { href: url, download: filename });
  a.click();
  URL.revokeObjectURL(url);`, "  await __showDownload(await res.blob(), filename);", rel);
    imports.push(`import { showDownload as __showDownload } from ${JSON.stringify(downloadModule)};`);
  }
  if (rel === "app/page.tsx") {
    const plan = `      </Card>\n      <p className="mt-4 text-sm text-muted" data-testid="sign-in-plan">`;
    out = must(out, plan, plan.replace("</Card>\n", "</Card>\n      <__SimNote />\n"), rel);
    imports.push(`import { SimNote as __SimNote } from ${JSON.stringify(simNoteModule)};`);
  }
  if (rel === "app/p/[project]/layout.tsx") {
    out = must(out, `text-slate-500">Prototype · mock sign-in</div>`, `text-slate-500"><__SimNote dark compact /></div>`, rel);
    imports.push(`import { SimNote as __SimNote } from ${JSON.stringify(simNoteModule)};`);
  }
  return imports.length ? addImports(out, imports) : out;
}

// The route table: every app/**/page.tsx with the layout.tsx files of its folders (not the root layout, which renders
// <html>), as the module "artifact:routes" for src/routes.tsx. Nothing is listed by hand, so new screens are picked up.
async function routeTable() {
  const appDir = path.join(web, "app");
  const routes = [];
  async function walk(dir, segs, layouts) {
    const entries = await readdir(dir, { withFileTypes: true });
    const names = new Set(entries.filter((e) => e.isFile()).map((e) => e.name));
    const here = segs.length && names.has("layout.tsx") ? [...layouts, path.join(dir, "layout.tsx")] : layouts;
    if (names.has("page.tsx")) routes.push({ path: "/" + segs.filter((s) => !/^\(.*\)$/.test(s)).join("/"), page: path.join(dir, "page.tsx"), layouts: here });
    for (const e of entries.filter((e) => e.isDirectory() && !e.name.startsWith("_") && !e.name.startsWith("@")).sort((a, b) => a.name.localeCompare(b.name)))
      await walk(path.join(dir, e.name), [...segs, e.name], here);
  }
  await walk(appDir, [], []);
  const files = [...new Set(routes.flatMap((r) => [r.page, ...r.layouts]))];
  const id = (f) => "M" + files.indexOf(f);
  const src = files.map((f) => `import ${id(f)} from ${JSON.stringify(f)};`).join("\n") +
    "\nexport const ROUTE_FILES = [\n" + routes.map((r) =>
      `  { path: ${JSON.stringify(r.path)}, page: ${id(r.page)}, layouts: [${r.layouts.map(id).join(", ")}] },`).join("\n") + "\n];\n";
  return { src, routes: routes.map((r) => r.path) };
}

const consolePlugin = {
  name: "console-artifact",
  setup(build) {
    build.onResolve({ filter: /^artifact:routes$/ }, () => ({ path: "routes", namespace: "artifact-routes" }));
    build.onLoad({ filter: /.*/, namespace: "artifact-routes" }, async () => {
      const t = await routeTable();
      console.log(`routes (${t.routes.length}): ${t.routes.join(" ")}`);
      return { contents: t.src, loader: "js", resolveDir: web };
    });
    build.onResolve({ filter: /^next\/link$/ }, () => ({ path: path.join(here, "src", "shims", "link.tsx") }));
    build.onResolve({ filter: /^next\/navigation$/ }, () => ({ path: path.join(here, "src", "shims", "navigation.ts") }));
    build.onResolve({ filter: /^next(\/|$)/ }, (a) => ({ errors: [{ text: `next module not shimmed: ${a.path}` }] }));
    build.onResolve({ filter: /\.css$/ }, (a) => ({ path: a.path, namespace: "ignored-css" }));
    build.onLoad({ filter: /.*/, namespace: "ignored-css" }, () => ({ contents: "", loader: "js" }));
    build.onLoad({ filter: /\.(ts|tsx)$/ }, async (a) => {
      if (!SRC_DIRS.some((d) => a.path.startsWith(d))) return undefined;
      const src = await readFile(a.path, "utf8");
      return { contents: transform(a.path, src), loader: a.path.endsWith(".tsx") ? "tsx" : "ts", resolveDir: path.dirname(a.path) };
    });
  },
};

async function buildJs() {
  await esbuild.build({
    entryPoints: [path.join(here, "src", "main.tsx")],
    bundle: true, minify: true, format: "iife", target: ["es2020"], platform: "browser",
    outfile: path.join(dist, "app.js"), jsx: "automatic", legalComments: "none", logLevel: "warning",
    tsconfig: path.join(web, "tsconfig.json"),
    alias: { "@": web },
    define: {
      "process.env.NEXT_PUBLIC_API_URL": JSON.stringify(API_URL),
      // The artifact is always the development (mock) sign-in over the in-browser API; no single sign-on.
      "process.env.NEXT_PUBLIC_AUTH_MODE": JSON.stringify("mock"),
      "process.env.NEXT_PUBLIC_SIGN_OUT_URL": JSON.stringify(""),
      "process.env.NEXT_PUBLIC_OPERATOR_CONSOLE_URL": JSON.stringify(""),
      "process.env.NODE_ENV": JSON.stringify("production"),
      "__ARTIFACT_API_URL__": JSON.stringify(API_URL),
    },
    plugins: [consolePlugin],
  });
}

async function buildCss() {
  const postcss = load("postcss");
  const tailwind = load("@tailwindcss/postcss");
  const from = path.join(web, "app", "globals.css");
  const css = await readFile(from, "utf8");
  const result = await postcss([tailwind({ base: web, optimize: { minify: true } })]).process(css, { from, to: path.join(dist, "app.css") });
  await writeFile(path.join(dist, "app.css"), result.css);
}

function html() {
  const esc = (s) => s.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>${esc(TITLE)}</title>
<meta name="claude:search" content="${esc(DESCRIPTION)}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="app.css">
</head>
<body class="min-h-screen antialiased">
<div id="root"></div>
<noscript>This console needs JavaScript.</noscript>
<script src="app.js"></script>
</body>
</html>
`;
}

await rm(dist, { recursive: true, force: true });
await mkdir(dist, { recursive: true });
await Promise.all([buildJs(), buildCss()]);
await writeFile(path.join(dist, "index.html"), html());
for (const f of ["index.html", "app.js", "app.css"]) {
  const s = await stat(path.join(dist, f));
  console.log(`${path.join("artifact", "dist", f)}  ${(s.size / 1024).toFixed(1)} KiB`);
}
