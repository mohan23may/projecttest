// B. Training (LLMOps): data, fine-tuning, evaluation, registry, your own weights (support-assistant)
const prep = require("./prep.cjs");
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, mScroll, top, go, ids, type, api, kpi } = X;
  const SA = `/p/${ids["support-assistant"]}`;
  const sheet = page.getByRole("dialog", { name: "Add a dataset" });
  let fts;
  const ft = (n) => fts.find((f) => f.output_model_name === n).id;
  return {
    prep: async () => { fts = (await api("GET", `/v1/workloads/fine-tunes?project_id=${ids["support-assistant"]}`)).items; await prep(X, SA + "/data?tab=datasets"); },
    list: async () => {
      fact("datasets", await text(page.locator("main")));
      await moveTo(page.getByRole("columnheader", { name: /Classification/i })); await sleep(1500);
      await moveTo(page.getByText("support-chats", { exact: true }));
    },
    s3: async () => {
      await click(page.getByRole("button", { name: "Add dataset" }), 600);
      await click(sheet.getByRole("radio", { name: /From object storage/ }), 500);
      await moveTo(sheet.locator("#dsuri")); fact("s3", await text(sheet));
      await sleep(1500);
      await moveTo(sheet.locator("#dsclass"));
    },
    upload: async () => {
      await click(sheet.getByRole("radio", { name: "Upload a file" }), 400);
      await sheet.locator("#file").setInputFiles("files/card-disputes.jsonl");
      await moveTo(sheet.getByText("card-disputes.jsonl")); await sleep(600);
      await moveTo(sheet.locator("#dsname")); await sleep(500);
      await moveTo(sheet.locator("#dsclass")); await sheet.locator("#dsclass").selectOption("confidential"); await sleep(600);
      await click(sheet.getByRole("button", { name: "Upload" }), 1500);
      fact("report", await text(sheet));
      await moveTo(sheet.locator("h3, h2, p").filter({ hasText: /example|valid/i }).first());
    },
    done: async () => {
      await click(sheet.getByRole("button", { name: "Done" }), 600);
      fact("datasets2", await text(page.locator("main")));
      await moveTo(page.getByText("card-disputes", { exact: true }));
    },
    retrieval: async () => {
      await click(page.getByRole("tab", { name: "Retrieval collections" }).or(page.getByRole("link", { name: "Retrieval collections" })), 600);
      await type(page.locator("#cname"), "card-policies");
      await click(page.getByRole("button", { name: "Create", exact: true }), 600);
      await click(page.getByRole("button", { name: "card-policies" }), 600);
      fact("coll", await text(page.locator("main")));
    },
    ingest: async () => {
      await moveTo(page.locator("#dtext")); await sleep(1000);
      await click(page.getByRole("button", { name: "Ingest", exact: true }), 800);
      await moveTo(page.getByRole("table", { name: "Documents" }));
    },
    search: async () => {
      await moveTo(page.locator("#squery")); await page.locator("#squery").fill("How long does an international transfer take?");
      await click(page.getByRole("button", { name: "Search", exact: true }), 800);
      fact("hits", await text(page.locator("ol").last()));
      await moveTo(page.locator("ol li").first());
    },
    ftlist: async () => {
      await go(SA + "/fine-tune?tab=fine-tunes");
      fact("list", await text(page.locator("main")));
      await moveTo(page.getByText("fee-maths-grpo", { exact: true })); await sleep(1500);
      await moveTo(page.getByText("support-tone-dpo", { exact: true }));
    },
    objectives: async () => {
      await click(page.getByRole("tab", { name: "New fine-tune" }), 600);
      for (const n of [/^Supervised fine-tuning/, /^Preference tuning/, /^Reinforcement fine-tuning/, /^Distillation/, /^Continued pre-training/, /^Vision-language/]) { await moveTo(page.getByRole("radio", { name: n })); await sleep(700); }
    },
    method: async () => {
      await scrollTo(page.getByText("2. Base model and method"), 90);
      await moveTo(page.locator("select").first()); await sleep(1200);
      for (const n of [/^LoRA/, /^QLoRA/, /^Full parameter/]) { await moveTo(page.getByRole("radio", { name: n })); await sleep(1200); }
      await moveTo(page.getByText("Training dataset"));
    },
    estimate: async () => {
      await scrollTo(page.getByText("Estimate and launch"), 90);
      fact("estimate", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Estimate and launch"))));
      await moveTo(page.getByText("Estimated cost")); await sleep(2000);
      await moveTo(page.getByText("gpu.H200.training")); await sleep(1500);
      // the rate-card note sits behind the info button beside "Rate card prices"
      await click(page.getByRole("button", { name: "About estimated cost" }), 300);
      await moveTo(page.getByRole("tooltip").getByText(/Prices come from the billing rate card/));
    },
    launch: async () => {
      await scrollTo(page.locator("#ft-out"), 300);
      await type(page.locator("#ft-out"), "support-sft-v2");
      await click(page.getByRole("button", { name: "Launch fine-tune" }), 1200);
      await page.waitForFunction(() => /\/fine-tune\/[0-9a-f-]{36}/.test(window.location.hash), null, { timeout: 10000 });
      await settle(); await top();
      fact("launched", await text(page.locator("main")).then((t) => t.slice(0, 800)));
      await moveTo(page.getByText("Status").first());
    },
    measures: async () => {
      await go(`${SA}/fine-tune/${ft("support-70b-qlora")}`);
      await scrollTo(page.getByText("Measures", { exact: true }), 80);
      fact("m70", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Measures"), t.indexOf("Training curves"))));
      await moveTo(page.getByText("Model FLOPs utilisation", { exact: true })); await sleep(2500);
      await moveTo(page.getByText("Goodput", { exact: true })); await sleep(2500);
      await moveTo(page.getByText("Where the time went"));
    },
    footnote: async () => {
      await click(page.getByRole("button", { name: "About where the time went" }), 300);
      await moveTo(page.getByRole("tooltip").getByText(/^Wall time from submission/)); await sleep(2500);
      // the MFU formula sits behind the "Formula" disclosure under the insights
      await scrollTo(page.getByRole("button", { name: "Formula" }), 600);
      await click(page.getByRole("button", { name: "Formula" }), 300);
      await moveTo(page.getByText(/^MFU = /)); await sleep(2500);
      await scrollTo(page.getByText("Insights", { exact: true }), 100);
      await moveTo(page.getByText("Checkpoint saves take a large share of the run")); await sleep(800);
      // each insight's finding sits behind its Details button
      await click(page.locator('ul[aria-label="Insights"] li', { hasText: "Checkpoint saves take a large share of the run" }).getByRole("button", { name: "Details" }), 700);
      await click(page.locator('ul[aria-label="Insights"] li', { hasText: "Start-up takes a large share of the run" }).getByRole("button", { name: "Details" }), 600);
      fact("insights", await text(page.locator('ul[aria-label="Insights"]')));
      await moveTo(page.getByText("Start-up takes a large share of the run"));
    },
    curves: async () => {
      await go(`${SA}/fine-tune/${ft("support-tone-dpo")}`);
      await scrollTo(page.getByText("Training curves"), 80);
      await moveTo(page.getByText("DPO reward margin")); await sleep(1500);
      await moveTo(page.getByText("DPO preference accuracy"));
    },
    checkpoints: async () => {
      await scrollTo(page.getByRole("table", { name: "Checkpoints" }), 200);
      await moveTo(page.getByText("lowest held-out loss")); await sleep(1500);
      const row = page.getByRole("row", { name: /lowest held-out loss/ });
      await click(row.getByRole("button", { name: "Register" }), 800);
      await moveTo(row.getByText("registered"));
      fact("ckpt", await text(page.getByRole("table", { name: "Checkpoints" })));
    },
    eval: async () => {
      await scrollTo(page.getByText("Evaluation", { exact: true }), 80);
      fact("eval", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Held-out loss"), t.indexOf("Run details"))));
      await moveTo(page.getByText("Benchmark gate (lm-eval, general)")); await sleep(1800);
      await moveTo(page.getByText("Judge win rate")); await sleep(1800);
      await moveTo(page.getByText("Tuned wins")); await sleep(1500);
      await scrollTo(page.getByRole("table", { name: "Benchmark tasks" }), 300);
      await moveTo(page.getByRole("table", { name: "Benchmark tasks" }));
    },
    manifest: async () => {
      await scrollTo(page.getByText("Run details"), 80);
      await click(page.getByRole("tab", { name: "TrainJob manifest" }), 600);
      fact("manifest", await text(page.locator("pre").last()).then((t) => t.slice(0, 600)));
      await moveTo(page.getByText(/kueue.x-k8s.io\/queue-name/));
    },
    compare: async () => {
      await go(`${SA}/fine-tune?tab=compare`);
      await click(page.getByRole("tab", { name: "MFU" }), 600);
      fact("compare", await text(page.locator("main")));
      await moveTo(page.getByRole("table").last());
    },
    promote: async () => {
      await go(`${SA}/evaluate?tab=promote`);
      fact("promote", await text(page.locator("main")));
      const row = page.getByRole("row", { name: /support-tone-dpo/ });
      await moveTo(row.getByText(/judge win rate/)); await sleep(1500);
      await click(row.getByRole("button", { name: "Promote" }), 1500);
      fact("promoted", await text(page.locator("main")));
      await moveTo(page.getByRole("row", { name: /support-tone-dpo/ }));
    },
    registry: async () => {
      await go(`${SA}/registry?tab=models`);
      await click(page.getByRole("button", { name: "support-tone-dpo", exact: true }), 800);
      fact("registry", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Versions of"))));
      await moveTo(page.getByText(/^Versions of/));
    },
    byom: async () => {
      await go(SA + "/fine-tune?tab=weights");
      fact("weights", await text(page.locator("main")));
      await moveTo(page.getByText("complaints-tone-lora", { exact: true }).first()); await sleep(1200);
      await moveTo(page.getByText("6 passed").first()); await sleep(800);
      await moveTo(page.getByText(/file_types, safetensors_header failed/).first());
    },
    import: async () => {
      await type(page.locator("#wi-name"), "vendor-full-model");
      await page.locator("#wi-kind").selectOption("full"); await moveTo(page.locator("#wi-kind"));
      await type(page.locator("#wi-lic"), "apache-2.0");
      await page.locator("#wi-files").setInputFiles(["files/pytorch_model.bin", "files/config.json"]); await moveTo(page.locator("#wi-files")); await sleep(800);
      fact("hashes", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Files"), t.indexOf("Files") + 400)));
      await click(page.getByRole("button", { name: "Import", exact: true }), 1500);
      fact("imported", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Weights imports"), t.indexOf("Weights imports") + 500)));
      await moveTo(page.getByText("vendor-full-model").filter({ visible: true }).last());
    },
  };
};
