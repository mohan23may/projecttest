// 0. The goal: Harbour Bank's need, and the three ways to consume AI Cloud (bare metal, platform, inference as a service).
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, go, ids } = X;
  const { tid } = require("./lib.cjs")(X);
  return {
    prep: async () => { await require("./prep.cjs")(X, "/projects"); },
    console: async () => {
      fact("nav", await text(page.locator("body")).then((t) => t.slice(0, 400)));
      await moveTo(page.getByRole("heading", { name: /projects/i }).first());
    },
    layers: async () => {
      await scrollTo(page.getByText("New project", { exact: true }), 120, 600);
      fact("layers", await text(page.locator("fieldset").first()));
      for (const l of ["Infrastructure", "AI workloads", "LLMOps", "Inference"]) { await moveTo(page.locator("fieldset").first().getByText(l, { exact: true })); await sleep(500); }
    },
    tiers: async () => {
      await go(`/p/${ids["support-assistant"]}/deployments?tab=new`);
      await click(page.getByRole("radio", { name: /^Your model/ }), 200);
      const o = (await page.locator("#src option").allInnerTexts()).find((x) => /canary/.test(x));
      await page.locator("#src").selectOption({ label: o });
      await click(page.getByRole("button", { name: "Continue" }), 400);
      fact("tiers", await text(page.locator("main")).then((t) => t.slice(0, 900)));
      for (const n of [/^Self-managed on bare metal/, /^Dedicated/, /^Serverless/]) { await moveTo(page.getByRole("radio", { name: n })); await sleep(900); }
    },
    outcome: async () => {
      await moveTo(page.getByText(/You can move up a tier later/).first());
    },
  };
};
