// 5. Train: a fine-tune (method, base, estimate, launch), a run in progress, the TrainJob it runs as (queue label,
// trainer image), the measures, and registering a checkpoint that a second admin must approve.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids, type, api } = X;
  const SA = `/p/${ids["support-assistant"]}`;
  let fts;
  const ft = (n) => fts.find((f) => f.output_model_name === n).id;
  return {
    prep: async () => {
      fts = (await api("GET", `/v1/workloads/fine-tunes?project_id=${ids["support-assistant"]}`)).items;
      await require("./prep.cjs")(X, SA + "/fine-tune?tab=new");
    },
    method: async () => {
      await moveTo(page.getByRole("radio", { name: /^Supervised fine-tuning/ })); await sleep(400);
      await scrollTo(page.getByText("2. Base model and method"), 90, 500);
      await moveTo(page.locator("select").first()); await sleep(500);
      await click(page.getByRole("radio", { name: /^LoRA/ }), 300);
      await moveTo(page.getByText("Training dataset"));
    },
    estimate: async () => {
      await scrollTo(page.getByText("Estimate and launch"), 90, 600);
      fact("estimate", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Estimate and launch"), t.indexOf("Estimate and launch") + 300)));
      await moveTo(page.getByText("Estimated cost")); await sleep(600);
      await scrollTo(page.locator("#ft-out"), 300, 300);
      await type(page.locator("#ft-out"), "harbour-sft");
      await click(page.getByRole("button", { name: "Launch fine-tune" }), 800);
      await page.waitForFunction(() => /\/fine-tune\/[0-9a-f-]{36}/.test(window.location.hash), null, { timeout: 10000 });
      await settle(); await top();
      fact("launched", await text(page.locator("main")).then((t) => t.slice(0, 300)));
      await moveTo(page.getByText("Status").first());
    },
    manifest: async () => {
      await scrollTo(page.getByText("Run details"), 80, 600);
      await click(page.getByRole("tab", { name: "TrainJob manifest" }), 500);
      const pre = page.locator("pre").last();
      fact("manifest", await text(pre).then((t) => t.slice(0, 1500)));
      await moveTo(pre.getByText(/kind: TrainJob/).first()); await sleep(500);
      await moveTo(pre.getByText(/queue-name/).first());
    },
    running: async () => {
      // Through the list, so the detail page mounts afresh for the other run.
      await go(`${SA}/fine-tune?tab=fine-tunes`);
      await go(`${SA}/fine-tune/${ft("fee-maths-grpo")}`);
      await page.getByText("fee-maths-grpo", { exact: false }).first().waitFor({ timeout: 10000 });
      await page.getByText("Mean reward").first().waitFor({ timeout: 10000 });
      fact("running", await text(page.locator("main")).then((t) => t.slice(0, 600)));
      await moveTo(page.getByText("Progress", { exact: true }).first()); await sleep(500);
      await scrollTo(page.getByText("Mean reward").first(), 200, 600);
      await moveTo(page.getByText("Mean reward").first());
    },
    measures: async () => {
      await go(`${SA}/fine-tune/${ft("support-70b-qlora")}`);
      await scrollTo(page.getByText("Measures", { exact: true }), 80, 500);
      fact("m70", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Measures"), t.indexOf("Measures") + 600)));
      await moveTo(page.getByText("Model FLOPs utilisation", { exact: true })); await sleep(600);
      await moveTo(page.getByText("GPUs (DCGM)", { exact: true }).first());
    },
    register: async () => {
      await go(`${SA}/fine-tune/${ft("support-tone-dpo")}`);
      await scrollTo(page.getByRole("table", { name: "Checkpoints" }), 150, 500);
      const row = page.getByRole("row", { name: /lowest held-out loss/ });
      await moveTo(row.getByText("lowest held-out loss")); await sleep(300);
      await click(row.getByRole("button", { name: "Register" }), 600);
      fact("eval", await text(page.locator("main")).then((t) => { const e = t.indexOf("Run details"); return t.slice(t.lastIndexOf("Evaluation", e), e).slice(0, 300); }));
      await moveTo(page.getByText(/^Benchmark gate/).first());
    },
    approve: async () => {
      await go(`${SA}/registry?tab=models`);
      await click(page.getByRole("button", { name: "support-tone-dpo", exact: true }), 600);
      const own = page.locator('[data-testid="version-own"]').first(); await own.waitFor();
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      fact("own", await text(own));
      fact("v2-approve", await page.locator('[data-testid="version-actions-2"] [data-testid="version-approve"]').count());
      await moveTo(own);
    },
    outcome: async () => {
      await moveTo(page.getByText("support-tone-dpo", { exact: true }).last()); await sleep(400);
      await moveTo(page.locator('[data-testid="version-own"]').first());
    },
  };
};
