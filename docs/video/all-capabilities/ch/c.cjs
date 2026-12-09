// C. Inference with vLLM and llm-d (support-assistant)
const prep = require("./prep.cjs");
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, mScroll, top, go, ids, type } = X;
  const SA = `/p/${ids["support-assistant"]}`;
  const tab = (n) => page.getByRole("tab", { name: n, exact: true }).first();
  const cont = () => click(page.getByRole("button", { name: "Continue" }), 600);
  return {
    prep: async () => { await prep(X, SA + "/model-catalogue"); },
    library: async () => {
      fact("lib", await text(page.locator("main")).then((t) => t.slice(0, 400)));
      await moveTo(page.getByRole("radio", { name: /^All models/ })); await sleep(800);
      await click(page.getByRole("radio", { name: /^NVIDIA NIM/ }), 600);
      await click(page.getByRole("radio", { name: /^Open models/ }), 600);
      await click(page.getByRole("radio", { name: /^Your models/ }), 600);
      await click(page.getByRole("radio", { name: /^All models/ }), 400);
    },
    card: async () => {
      await click(page.getByRole("radio", { name: /^Open models/ }), 300);
      await type(page.locator("#lib-q"), "llama-3.1-8b-instruct"); await settle();
      await click(page.getByText("llama-3.1-8b-instruct", { exact: true }).first(), 800);
      const s = page.getByRole("dialog").first();
      fact("card", await text(s));
      await moveTo(s.getByText(/Licen[cs]e/).first()); await sleep(1500);
      await moveTo(s.getByText("Serve it as")); await sleep(1000);
    },
    tiers: async () => {
      await page.keyboard.press("Escape"); await settle();
      await go(SA + "/deployments?tab=new");
      await moveTo(page.getByRole("radio", { name: /^NVIDIA NIM/ })); await sleep(700);
      await moveTo(page.getByRole("radio", { name: /^Open model/ })); await sleep(700);
      await click(page.getByRole("radio", { name: /^Your model/ }), 400);
      await moveTo(page.locator("#src")); fact("hf", (await page.locator("#src option").allInnerTexts()).join("|"));
      await page.locator("#src").selectOption({ label: (await page.locator("#src option").allInnerTexts()).find((o) => /support-assistant-lora/.test(o)) }); await sleep(500);
      await cont();
      fact("tiers", await text(page.locator("main")));
      for (const n of [/^Serverless/, /^Dedicated/, /^Shared fleet/, /^Self-managed on bare metal/]) { await moveTo(page.getByRole("radio", { name: n })); await sleep(900); }
    },
    plan: async () => {
      await click(page.getByRole("radio", { name: /^Dedicated/ }), 300);
      await cont();
      await moveTo(page.locator("#requests_per_minute")); await sleep(500);
      await moveTo(page.locator("#sd")); await page.locator("#sd").selectOption({ label: "EAGLE-3 draft head" }); await sleep(500);
      await type(page.locator("#dm"), "s3://models/drafts/eagle3-8b", 15);
      await click(page.getByRole("button", { name: /Get a plan/ }), 1000);
      fact("plan", await text(page.locator("main")));
      await moveTo(page.getByText("Monthly estimate"));
    },
    notes: async () => {
      await moveTo(page.getByText(/^Single tenant/).first()); await sleep(1500);
      await moveTo(page.getByText(/^Speculative decoding: an EAGLE-3/).first()); await sleep(1500);
    },
    review: async () => {
      await cont(); await top();
      fact("review", await text(page.locator("main")));
      await moveTo(page.getByText(/vllm-endpoint chart/).first()); await sleep(1500);
      await moveTo(page.getByText("Applied by Argo CD").first()); await sleep(1000);
      await click(tab("Values"), 500);
      fact("values", await text(page.locator("pre").first()).then((t) => t.slice(0, 1500)));
    },
    manifests: async () => {
      await click(tab("Deployment"), 600);
      await moveTo(page.getByText(/--speculative-config/).first());
      fact("depl", await text(page.locator("pre").first()).then((t) => t.slice(0, 2000)));
    },
    create: async () => {
      await scrollTo(page.locator("#dn"), 300);
      await type(page.locator("#dn"), "chat-small");
      await click(page.getByRole("button", { name: "Create deployment" }), 1000);
      fact("created", await text(page.locator("main")).then((t) => t.slice(0, 500)));
    },
    shared: async () => {
      await go(SA + "/deployments?tab=list"); await go(SA + "/deployments?tab=new");
      await click(page.getByRole("radio", { name: /^Open model/ }), 300);
      await page.locator("#src").selectOption({ label: (await page.locator("#src option").allInnerTexts()).find((o) => /^qwen2\.5-7b-instruct/.test(o)) }); await sleep(300);
      await cont();
      await click(page.getByRole("radio", { name: /^Shared fleet/ }), 300);
      await cont();
      await click(page.getByRole("button", { name: /Get a plan/ }), 800);
      fact("shared-plan", await text(page.locator("main")));
      await cont(); await top();
      fact("shared-review", await text(page.locator("main")));
      for (const n of [/^InferencePool/, /^InferenceObjective/, /^HelmRelease/]) {
        const t = page.getByRole("tab", { name: n }).first();
        if (await t.count()) { await click(t, 300); await moveTo(page.locator("pre").last()); await sleep(1400); } else console.log("MOVETO missing tab", String(n));
      }
    },
    detail: async () => {
      await go(SA + "/deployments?tab=list");
      fact("list", await text(page.locator("main")));
      await click(page.getByText("chat-small", { exact: true }).first(), 800);
      fact("detail", await text(page.locator("main")));
      await moveTo(page.getByText("Time to first token").first()); await sleep(1200);
      await moveTo(page.getByText("Time per output token").first());
    },
    autoscale: async () => {
      await scrollTo(page.getByText("Autoscaling", { exact: true }), 200);
      await click(page.getByRole("checkbox", { name: /Scale to zero/ }), 300);
      await moveTo(page.locator("#as-max")); await page.locator("#as-max").fill("2"); await sleep(400);
      await click(page.getByRole("button", { name: "Save scaling" }), 800);
      fact("scaled", await text(page.locator("main")));
      await moveTo(page.getByText(/Holds 0 GPUs when idle/).first());
    },
    scaledobject: async () => {
      const so = page.getByRole("tab", { name: /ScaledObject/ }).first();
      await scrollTo(so, 300); await click(so, 500);
      await moveTo(page.getByText(/minReplicaCount/).first());
    },
    lora: async () => {
      await go(SA + "/registry?tab=adapters");
      await moveTo(page.locator("#aep")); await page.locator("#aep").selectOption({ label: (await page.locator("#aep option").allInnerTexts()).find((o) => o.startsWith("support-chat")) }); fact("aver", (await page.locator("#aver option").allInnerTexts()).join("|"));
      await page.locator("#aver").selectOption({ label: (await page.locator("#aver option").allInnerTexts()).find((o) => o.startsWith("support-assistant-lora")) }); await moveTo(page.locator("#aver"));
      await type(page.locator("#aname"), "support-tone");
      await click(page.getByRole("button", { name: "Load adapter" }), 1000);
      fact("lora", await text(page.locator("main")));
      await moveTo(page.getByText("loaded").first());
    },
    endpoints: async () => {
      await go(SA + "/deployments?tab=endpoints");
      fact("eps", await text(page.locator("main")));
      await moveTo(page.getByText("10% canary").first()); await sleep(1500);
      await click(page.getByRole("row", { name: /support-chat/ }).getByRole("button", { name: "Promote" }), 1000);
      fact("eps2", await text(page.getByRole("row", { name: /support-chat/ })));
    },
  };
};
