// 6. Serve with inference as a service: deploy an endpoint from a registered version, let the optimiser pick
// quantisation and speculative decoding and apply it, create an inference key, and try it in the playground.
// Prep: the reasoning model is found by asking each serverless chat model for reasoning through a throwaway key.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids, type, api } = X;
  const { tid } = require("./lib.cjs")(X);
  const SA = `/p/${ids["support-assistant"]}`, pid = ids["support-assistant"];
  const cont = () => click(page.getByRole("button", { name: "Continue" }), 500);
  let reasoner = null, secret = "";
  return {
    prep: async () => {
      const key = await api("POST", `/v1/api-keys?project_id=${pid}`, { name: "probe", scopes: ["inference"] });
      const models = (await api("GET", "/v1/inference/serverless/models")).items.filter((m) => m.type === "chat").map((m) => m.model);
      for (const m of models) {
        const r = await page.evaluate(async ([k, m]) => (await fetch("https://api.cloud.example/v1/inference/chat/completions", { method: "POST",
          headers: { authorization: "Bearer " + k, "content-type": "application/json" },
          body: JSON.stringify({ model: m, messages: [{ role: "user", content: "hi" }], max_tokens: 4, reasoning_effort: "low" }) })).json(), [key.secret, m]);
        if (r.choices?.[0]?.message?.reasoning) { reasoner = m; break; }
      }
      await api("DELETE", `/v1/api-keys/${key.id}?project_id=${pid}`);
      fact("reasoner-found", !!reasoner);
      await require("./prep.cjs")(X, SA + "/deployments?tab=new");
    },
    source: async () => {
      await click(page.getByRole("radio", { name: /^Your model/ }), 300);
      const o = (await page.locator("#src option").allInnerTexts()).find((x) => /canary/.test(x));
      await moveTo(page.locator("#src")); await page.locator("#src").selectOption({ label: o }); await sleep(400);
      await cont();
      await click(page.getByRole("radio", { name: /^Dedicated/ }), 300);
      await cont();
    },
    plan: async () => {
      const sd = await page.locator("#sd option").allInnerTexts();
      await moveTo(page.locator("#sd")); await page.locator("#sd").selectOption({ label: sd.find((x) => /n-gram/i.test(x)) }); await sleep(400);
      await click(page.getByRole("button", { name: /Get a plan/ }), 800);
      fact("plan", await text(page.locator("main")).then((t) => t.slice(t.indexOf("GPUs"), t.indexOf("GPUs") + 900)));
      await moveTo(page.getByText("Monthly estimate")); await sleep(500);
      await moveTo(page.getByText(/^Speculative decoding:/).first());
    },
    create: async () => {
      await cont(); await top();
      await scrollTo(page.locator("#dn"), 300, 300);
      await type(page.locator("#dn"), "harbour-chat");
      await moveTo(page.getByText(/vllm-endpoint chart/).first()); await sleep(400);
      await click(page.getByRole("button", { name: "Create deployment" }), 800);
      fact("created", await text(page.locator("main")).then((t) => t.slice(0, 400)));
      await moveTo(page.getByText(/is being created/).first());
    },
    optimiser: async () => {
      await go(SA + "/registry?tab=optimiser");
      await tid("opt-workloads").waitFor();
      await moveTo(tid("opt-workloads")); await sleep(400);
      await click(tid("opt-workload-code").getByRole("radio"), 400);
      await scrollTo(tid("opt-recommend"), 500, 500);
      await click(tid("opt-recommend").getByRole("button"), 600);
      await tid("opt-recommendation").waitFor(); await settle();
      await scrollTo(tid("opt-recommendation"), 90, 600);
      fact("rec", await text(tid("opt-engine")));
      fact("recall", await text(tid("opt-recommendation")).then((t) => t.slice(0, 4000)));
      await moveTo(tid("opt-engine").getByText("Precision", { exact: true }).first());
    },
    spec: async () => {
      const f = tid("opt-flags");
      await scrollTo(f.getByText(/^Speculative decoding:/).first(), 300, 700).catch(() => undefined);
      const sp = f.getByText(/^Speculative decoding: ngram/).first();
      fact("spec", await text(sp));
      await moveTo(sp); await sleep(500);
      await scrollTo(tid("opt-cost"), 200, 700);
      fact("cost", await text(tid("opt-cost")).then((t) => t.slice(0, 200)));
      await moveTo(tid("opt-cost"));
    },
    quantise: async () => {
      await scrollTo(tid("opt-recipe"), 120, 700);
      fact("recipe", await text(tid("opt-recipe")).then((t) => t.slice(0, 300)));
      await moveTo(tid("opt-recipe"));
    },
    apply: async () => {
      await scrollTo(tid("opt-apply"), 400, 700);
      await type(tid("opt-apply-name"), "harbour-code");
      await click(tid("opt-apply").getByRole("button"), 800);
      await tid("opt-apply-link").waitFor();
      fact("applied", await text(tid("opt-applied")));
      await moveTo(tid("opt-apply-link"));
    },
    key: async () => {
      await go(SA + "/gateway?tab=keys");
      await page.addStyleTag({ content: '[role="dialog"] pre { filter: blur(7px) }' });
      await click(page.getByRole("button", { name: "Create API key" }).first(), 400);
      await type(page.locator("#kname"), "harbour-app");
      await click(page.getByRole("button", { name: "Create key" }), 800);
      const d = page.getByRole("dialog").first();
      secret = (await d.innerText()).match(/sk-[A-Za-z0-9_-]{8,}/)?.[0] ?? "";
      fact("secret-found", !!secret);
      await moveTo(d.getByText(/Copy your API key/).first()); await sleep(800);
      await click(page.getByRole("button", { name: "Done" }), 500);
      fact("keys", await text(page.getByRole("row", { name: /harbour-app/ })));
      await moveTo(page.getByRole("row", { name: /harbour-app/ }));
    },
    playground: async () => {
      await go(SA + "/playground?tab=chat");
      const k = page.locator("#pg-key"); await moveTo(k); await k.fill(secret); await sleep(300);
      await click(page.getByRole("button", { name: "Use", exact: true }), 400);
      await moveTo(page.locator("#pg-model")); await page.locator("#pg-model").selectOption(reasoner); await sleep(300);
      const lp = page.getByTestId("pg-logprobs"); await lp.scrollIntoViewIfNeeded(); await moveTo(lp); await lp.check();
      const ef = page.getByTestId("pg-effort"); await ef.scrollIntoViewIfNeeded(); await moveTo(ef); await ef.selectOption("high"); await sleep(300);
      await top();
    },
    chat: async () => {
      await type(page.locator("#pg-msg"), "Summarise our refund policy in one line.", 25);
      await page.locator("#pg-msg").press("Enter");
      await page.getByTestId("pg-logprob-tokens").last().waitFor(); await settle(); await top();
      await click(page.getByTestId("pg-reasoning").last().locator("summary"), 400);
      fact("reasoning", await text(page.getByTestId("pg-reasoning").last()));
      await moveTo(page.getByTestId("pg-logprob-tokens").last());
    },
    outcome: async () => {
      await moveTo(page.getByTestId("pg-reasoning").last()); await sleep(400);
      await moveTo(page.locator("#pg-key").or(page.getByText(/this tab only/)).first());
    },
  };
};
