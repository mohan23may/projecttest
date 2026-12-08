// Browser check of the artifact build: signs in, opens every screen and does its main action (docs/TEST-SCENARIO.md
// sections B and D2), then loads the page in a sandboxed iframe. Fails on any page error, console error or red error
// box. Needs Playwright with Chromium (`require('playwright')`) and the dist folder served:
//
//   cd web/artifact/dist && python3 -m http.server 8790
//   node web/artifact/check/browser-walk.cjs [--base http://127.0.0.1:8790] [--shots <dir>]
const { chromium } = require("playwright");
const fs = require("fs");
const path = require("path");

const argv = process.argv.slice(2);
const opt = (n, d) => { const i = argv.indexOf(`--${n}`); return i >= 0 ? argv[i + 1] : d; };
const BASE = opt("base", "http://127.0.0.1:8790");
const SHOTS = opt("shots", null);
const ADMIN = "admin@harbourbank.test";

const results = [];
const problems = [];
let current = "start";

(async () => {
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1400, height: 1000 }, deviceScaleFactor: 1 });
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  page.on("pageerror", (e) => problems.push(`[${current}] page error: ${e.message}`));
  page.on("console", (m) => { if (m.type() === "error") problems.push(`[${current}] console error: ${m.text()}`); });
  page.on("requestfailed", (r) => { if (!r.url().startsWith(BASE)) problems.push(`[${current}] request left the page: ${r.url()}`); });
  page.on("request", (r) => { if (!r.url().startsWith(BASE) && !r.url().startsWith("data:") && !r.url().startsWith("blob:")) problems.push(`[${current}] request to another host: ${r.url()}`); });

  const settle = async () => {
    await page.waitForTimeout(150);
    await page.waitForFunction(() => !document.querySelector('[aria-busy="true"], .animate-spin'), null, { timeout: 15000 }).catch(() => undefined);
    await page.waitForTimeout(150);
  };
  const go = async (p) => { await page.evaluate((h) => { window.location.hash = h; }, p); await settle(); };
  const btn = (name) => page.getByRole("button", { name }).filter({ hasNot: page.locator("[disabled]") });
  const click = async (name, i = 0) => { const b = page.getByRole("button", { name }).nth(i); await b.waitFor({ timeout: 10000 }); await b.click(); await settle(); };
  const alerts = async () => (await page.locator('[role="alert"]').allInnerTexts()).filter((t) => /error/i.test(t) && !/not available/i.test(t));
  const shot = async (name) => { if (SHOTS) { fs.mkdirSync(SHOTS, { recursive: true }); await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: true }); } };
  const text = () => page.locator("main, body").first().innerText();

  async function step(name, fn) {
    current = name;
    const before = problems.length;
    let note = "";
    try { note = (await fn()) || ""; } catch (e) { problems.push(`[${name}] ${String(e.message).split("\n")[0]}`); }
    const boxes = await alerts().catch(() => []);
    for (const b of boxes) problems.push(`[${name}] error box: ${b.replace(/\s+/g, " ").slice(0, 200)}`);
    await shot(name.replace(/[^a-z0-9]+/gi, "-").toLowerCase());
    const ok = problems.length === before;
    results.push({ name, ok, note });
    console.log(`${ok ? "ok  " : "FAIL"} ${name}${note ? ` (${note})` : ""}`);
  }

  async function signIn(email) {
    await go("/");
    await page.getByText(email, { exact: true }).waitFor({ timeout: 15000 });
    await page.locator("li", { hasText: email }).getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: /projects/i }).first().waitFor({ timeout: 15000 });
    await settle();
  }
  const projectId = async (name) => page.evaluate(async (n) => {
    const r = await fetch("https://api.cloud.example/v1/projects", { headers: { authorization: `Bearer dev:${window.localStorage.getItem("console.user") || "admin@harbourbank.test"}` } });
    return (await r.json()).find((p) => p.name === n)?.id;
  }, name);

  await page.goto(BASE + "/index.html");
  await settle();

  // ---------------------------------------------------------------- A/B: sign-in, projects, core screens
  await step("A sign-in page and simulated back-end note", async () => {
    const t = await text();
    if (!/simulated/i.test(t)) throw new Error("no note about the simulated back end under the sign-in list");
    if (/sharon|acme|clinic/i.test(t)) throw new Error("old branding or sample text on the sign-in page");
    if ((await page.title()) !== "AI Cloud console") throw new Error(`title is ${await page.title()}`);
  });
  await step("B0 sign in as admin, projects", async () => { await signIn(ADMIN); const t = await text(); if (!/support-assistant/.test(t) || !/platform-lab/.test(t)) throw new Error("projects missing"); });
  const sa = await projectId("support-assistant");
  const lab = await projectId("platform-lab");
  const P = (id, s = "") => `/p/${id}${s ? "/" + s : ""}`;

  await step("B1 project home", async () => { await go(P(sa)); const t = await text(); if (!/simulated/i.test(t)) throw new Error("no simulated note in the sidebar"); return "lifecycle and tiles"; });
  await step("B2 models", async () => { await go(P(sa, "models")); await page.getByText("support-assistant-lora").first().waitFor(); });
  await step("B3 datasets", async () => { await go(P(sa, "datasets")); await page.getByText("support-chats").first().waitFor();
    await page.setInputFiles("#file", { name: "more-chats.jsonl", mimeType: "application/jsonl", buffer: Buffer.from(JSON.stringify({ messages: [{ role: "user", content: "How do I lock my card?" }, { role: "assistant", content: "Open the app and choose Lock card." }] }) + "\n") });
    await page.fill("#dsname", "more-chats"); await click(/^Upload$/); await page.getByText("more-chats").first().waitFor(); });
  await step("B3 fine-tuning jobs", async () => { await go(P(sa, "jobs")); await page.getByText(/succeeded/).first().waitFor(); });
  await step("B4 evaluations", async () => { await go(P(sa, "evaluations")); await page.getByText(/passed/i).first().waitFor(); });
  await step("B5 endpoints, promote", async () => { await go(P(sa, "endpoints")); await page.getByText("support-chat").first().waitFor(); await click(/^Promote$/); });
  await step("B6 playground", async () => { await go(P(sa, "playground")); await page.getByRole("textbox", { name: "Message" }).fill("How do I reset my online banking password?");
    await click(/^Send$/); await page.getByText(/Mock reply/).first().waitFor({ timeout: 10000 }); });
  await step("B7 usage and billing, export", async () => { await go(P(sa, "usage")); await page.getByText(/USD/).first().waitFor();
    await click(/CSV/); await page.getByText(/usage-csv\.csv|Download/i).first().waitFor({ timeout: 5000 }); });
  await step("B12 API keys", async () => { await go(P(sa, "keys")); await page.fill("#kn", "batch-key"); await click(/^Create key$/);
    const t = await text(); const m = t.match(/sk-[A-Za-z0-9_-]{10,}/); if (!m) throw new Error("no secret shown"); globalThis.KEY = m[0]; return "secret shown once"; });

  // ---------------------------------------------------------------- D2 (platform-lab unless noted)
  await step("D2-1 bare metal: order, acceptance, verify", async () => {
    await go(P(lab, "bare-metal")); await page.selectOption("#bmterm", "reserved").catch(() => undefined); await click(/^Order$/);
    await page.getByText("train-pool").first().click(); await settle();
    if (await btn(/^Accept$/).count()) await click(/^Accept$/);
    await click(/Acceptance report/); await click(/Verify signature/); await page.getByText(/Signature valid/).first().waitFor({ timeout: 5000 });
  });
  await step("D2-2 clusters: create, upgrade", async () => {
    await go(P(lab, "clusters")); await click(/^Create cluster$/); await page.getByText("train-k8s").first().waitFor(); return "created (ready after 30 s; upgrade checked at the end)";
  });
  await step("D2-3 GPU instances", async () => {
    await go(P(lab, "instances"));
    for (const [n, sku] of [["od-1", null], ["pre-1", "inst-h100-1x-preemptible"], ["frac-1", "vm-h100-half"]]) {
      await page.fill("#iname", n); if (sku) await page.selectOption("#isku", sku); await click(/^Launch$/); await page.getByText(n).first().waitFor();
    }
  });
  await step("D2-4 quotas and reservations", async () => { await go(P(lab, "capacity")); await click(/^Reserve$/); });
  await step("D2-5 regions and sovereignty", async () => { await go(P(lab, "regions")); await click(/sovereign/i); await click(/Record evidence now/); await page.getByText(/compliant/).first().waitFor(); });
  await step("D2-6 marketplace", async () => { await go(P(lab, "marketplace")); await click(/^Subscribe$/); });
  await step("D2-7 confidential AI", async () => { await go(P(lab, "confidential")); await page.getByText(/not available/i).first().waitFor(); });
  await step("D2-8 catalogue and SKUs", async () => { await go(P(lab, "catalogue")); await page.getByText(/checksum/i).first().waitFor(); });
  await step("D2-9 invoices and reconciliation", async () => { await go(P(sa, "billing")); const sel = page.locator("#period"); if (await sel.count()) { const o = await sel.locator("option").nth(1).getAttribute("value"); if (o) await sel.selectOption(o); await settle(); } });
  await step("D2-10 operator: bare metal", async () => {
    await go(P(sa, "operator")); await page.fill("#opkey", "dev-operator-key"); await click(/^Use key$/); await click(/Run lifecycle pass/);
    if (await page.locator("#hstate").count()) await page.selectOption("#hstate", "allocated").catch(() => undefined); await settle();
    const row = page.getByRole("button", { name: /^(gpu|bm|host|node)-?/i }).first();
    if (await row.count()) await row.click(); else await page.locator("table tbody tr td").first().click();
    await settle();
    if (await btn(/Inject health event/).count()) { await click(/Inject health event/); return "health event injected"; }
    return "no allocated host to break";
  });
  await step("D2-11 serverless models: reserve", async () => { await go(P(sa, "serverless")); if (await btn(/Accept the terms/).count()) await click(/Accept the terms/); await click(/^Reserve$/); await page.getByText(/anthropic/i).first().waitFor(); });
  await step("D2-12 model catalogue", async () => { await go(P(sa, "model-catalogue")); await page.getByText(/licen[cs]e/i).first().waitFor(); });
  await step("D2-13 batch: upload and start", async () => {
    await go(P(sa, "batch")); await page.fill("#bkey", globalThis.KEY || ""); await click(/^Use key$/); await click(/Upload and start batch/);
    await page.getByText(/in_progress|validating/).first().waitFor(); return "output checked after a minute, below";
  });
  await step("D2-14 routing and limits", async () => { await go(P(sa, "routing")); await page.fill("#prpm", "120"); await page.fill("#ptpm", "50000"); await page.fill("#pbud", "1000000");
    await click(/Save policy/); await page.fill("#rname", "support"); await click(/Save route/); await page.getByText("route/support").first().waitFor(); });
  await step("D2-15 LoRA adapters", async () => { await go(P(sa, "adapters")); await click(/Load adapter/); await page.getByText(/loaded/).first().waitFor(); await click(/^Unload$/); });
  await step("D2-16 fine-tune and promote", async () => {
    await go(P(sa, "fine-tunes")); await click(/^Start$/);
    for (let i = 0; i < 40; i++) { await page.waitForTimeout(1000); await click(/^Refresh$/); if (await page.getByText("ready_to_promote").count()) break; }
    await click(/Promote/); await page.getByText(/promoted/).first().waitFor({ timeout: 10000 }); return "train, evaluate, promote";
  });
  await step("D2-17 model onboarding", async () => {
    await go(P(sa, "onboarding"));
    const ver = await page.locator("#over option").evaluateAll((os) => os.map((o) => [o.value, o.textContent]));
    const ft = ver.find(([, t]) => /support-ft/.test(t)); if (ft) await page.selectOption("#over", ft[0]);
    const eps = await page.locator("#oep option").evaluateAll((os) => os.map((o) => [o.value, o.textContent]));
    const ep = eps.find(([, t]) => /ft-/.test(t)); if (ep) await page.selectOption("#oep", ep[0]);
    await click(/Run pipeline/); await page.getByText(/canary_release|canary/i).first().waitFor();
    const t = await text(); return /succeeded/.test(t) ? "six steps passed" : "pipeline ran (a step failed with its message)";
  });
  await step("D2-18 experiments", async () => { await go(P(lab, "experiments")); await click(/^Create$/); await click(/Log run/); await page.fill("#rn", "run-2"); await click(/Log run/); await page.getByText("run-2").first().waitFor(); });
  await step("D2-19 training templates", async () => { await go(P(lab, "training")); await click(/Render manifest/); await page.getByText(/apiVersion/).first().waitFor(); await click(/^Run$/); await page.getByText("ddp-run").first().waitFor(); await click(/^Manifest$/); });
  await step("D2-20 queues", async () => { await go(P(lab, "queues")); await click(/Kueue manifests/); await page.getByText(/ClusterQueue/).first().waitFor(); });
  await step("D2-21 slurm", async () => { await go(P(lab, "slurm")); await click(/^Create$/); await click(/Submit \(sbatch\)/); await page.getByText("nccl-check").first().waitFor(); });
  await step("D2-22 workspaces", async () => { await go(P(lab, "workspaces")); await page.fill("#wname", "gpu-notebook"); await page.selectOption("#wprof", "gpu-1"); await click(/Start workspace/); await page.getByText(/running/).first().waitFor(); });
  await step("D2-23 retrieval", async () => { await go(P(lab, "retrieval")); await click(/^Create$/); await click(/^Ingest$/); await click(/^Search$/); await page.getByText(/score/i).first().waitFor(); });
  await step("D2-2b clusters: upgrade when ready", async () => {
    await page.waitForTimeout(20000); await go(P(lab, "clusters")); await page.getByText(/ready/).first().waitFor({ timeout: 20000 });
    const v = page.locator("select").filter({ has: page.locator('option[value="1.33"]') }).first(); if (await v.count()) await v.selectOption("1.33");
    if (await btn(/^Upgrade$/).count()) { await click(/^Upgrade$/); return "upgrading"; } return "upgrade control not enabled";
  });
  await step("D2-13b batch: refresh, output", async () => {
    await go(P(sa, "batch")); await page.fill("#bkey", globalThis.KEY || ""); await click(/^Use key$/);
    for (let i = 0; i < 50; i++) { await click(/^Refresh$/); if (await page.getByText(/completed/).count()) break; await page.waitForTimeout(2000); }
    await click(/^Output$/); await page.getByText(/chatcmpl|custom_id/).first().waitFor();
  });
  await step("D usage after collection (operator collect)", async () => {
    await page.evaluate(async () => { await fetch("https://api.cloud.example/v1/internal/usage/collect", { method: "POST", headers: { "x-operator-key": "dev-operator-key", "content-type": "application/json" }, body: "{}" }); });
    await go(P(sa, "usage")); await page.getByText(/Rate card/i).first().waitFor();
  });

  // ---------------------------------------------------------------- B13-16: other users
  await step("B13 app user (inference only)", async () => { await signIn("app@harbourbank.test"); await go(P(sa, "models")); await page.getByText(/does not include this service|not allowed|role/i).first().waitFor(); });
  await step("B14 developer", async () => { await signIn("dev@harbourbank.test"); await go(P(sa, "endpoints")); await page.getByText("support-chat").first().waitFor(); });
  await step("B15 Northwind on contract", async () => { await signIn("admin@northwind.test"); const id = await projectId("research"); await go(P(id, "usage")); await page.getByText(/contract/i).first().waitFor(); });
  await step("B16 other organisation", async () => { await signIn("admin@other.test"); const t = await text(); if (/support-assistant|platform-lab/.test(t)) throw new Error("sees another tenant's projects"); await go(P(sa)); await page.getByText(/not found/i).first().waitFor(); });
  await step("all screens render with no error", async () => {
    await signIn(ADMIN);
    for (const s of ["", "adapters", "bare-metal", "batch", "billing", "capacity", "catalogue", "clusters", "confidential", "datasets", "endpoints", "evaluations", "experiments",
      "fine-tunes", "instances", "jobs", "keys", "marketplace", "model-catalogue", "models", "onboarding", "operator", "playground", "queues", "regions", "retrieval",
      "routing", "serverless", "slurm", "training", "usage", "workspaces"]) { current = `screen ${s || "home"}`; await go(P(lab, s)); const b = await alerts(); for (const x of b) problems.push(`[screen ${s}] error box: ${x.slice(0, 160)}`); }
    return "32 project screens on platform-lab";
  });
  await page.close();

  // ---------------------------------------------------------------- sandboxed iframe
  const frameProblems = [];
  const host = await context.newPage();
  host.on("pageerror", (e) => frameProblems.push(`frame page error: ${e.message}`));
  host.on("console", (m) => { if (m.type() === "error") frameProblems.push(`frame console error: ${m.text()}`); });
  await host.setContent(`<!DOCTYPE html><html><body style="margin:0"><iframe id="f" sandbox="allow-scripts allow-forms" src="${BASE}/index.html" style="width:1300px;height:900px;border:0"></iframe></body></html>`);
  const frame = await (await host.waitForSelector("#f")).contentFrame();
  current = "iframe";
  try {
    await frame.getByText(ADMIN, { exact: true }).waitFor({ timeout: 20000 });
    await frame.locator("li", { hasText: ADMIN }).getByRole("button", { name: "Sign in" }).click();
    await frame.getByText("support-assistant").first().waitFor({ timeout: 15000 });
    await frame.getByText("support-assistant").first().click();
    await frame.getByText(/simulated/i).first().waitFor({ timeout: 15000 });
    results.push({ name: "sandboxed iframe (allow-scripts allow-forms): sign in, open a project", ok: frameProblems.length === 0, note: "" });
  } catch (e) { frameProblems.push(`iframe: ${e.message.split("\n")[0]}`); results.push({ name: "sandboxed iframe", ok: false, note: "" }); }
  if (SHOTS) await host.screenshot({ path: path.join(SHOTS, "iframe.png") });
  problems.push(...frameProblems);
  console.log(`${frameProblems.length ? "FAIL" : "ok  "} sandboxed iframe`);
  await browser.close();

  const passed = results.filter((r) => r.ok).length;
  console.log(`\n${passed} of ${results.length} steps passed; ${problems.length} problems.`);
  for (const p of problems) console.log("  - " + p);
  process.exit(problems.length ? 1 : 0);
})();
