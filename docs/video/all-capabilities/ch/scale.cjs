// 7. Scale: endpoint replicas, a route through the gateway with fallback, what KV-cache reuse saved, a request for
// more capacity (a developer adds demand, the organisation admin approves and raises the quota), and more bare metal.
// Prep: harbour-chat is applied from the optimiser and harbour-train (one node) is ordered in my-lab, through the API.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids, type, api } = X;
  const { tid, switchTo } = require("./lib.cjs")(X);
  const SA = `/p/${ids["support-assistant"]}`, ML = `/p/${ids["my-lab"]}`, RM = `/p/${ids["risk-models"]}`;
  let dep;
  return {
    prep: async () => {
      dep = (await api("POST", `/v1/optimiser/apply?project_id=${ids["support-assistant"]}`, { workload: "chat", name: "harbour-chat" })).deployment.id;
      const a = await api("POST", `/v1/bare-metal?project_id=${ids["my-lab"]}`, { name: "harbour-train", gpu_type: "H100", nodes: 1 });
      fact("prep", `${dep ? "deployment" : "no deployment"}, ${a.name}`);
      await require("./prep.cjs")(X, `${SA}/deployments/${dep}`);
    },
    replicas: async () => {
      await scrollTo(page.getByText("Autoscaling", { exact: true }), 200, 500);
      const mx = page.locator("#as-max"); await moveTo(mx); await mx.fill("4"); await sleep(400);
      await click(page.getByRole("button", { name: "Save scaling" }), 800);
      fact("scaled", await text(page.locator("main")).then((t) => { const i = t.indexOf("Autoscaling"); return t.slice(i, i + 400); }));
      await moveTo(page.getByText(/^Holds /).first());
    },
    route: async () => {
      await go(SA + "/gateway?tab=routing");
      await click(page.getByRole("button", { name: "New route" }).first(), 500);
      const s = page.getByRole("dialog").first();
      await type(s.locator("#rt-name"), "harbour");
      const t0 = s.locator("#rt-t-0"); const to = await t0.locator("option").allInnerTexts();
      await moveTo(t0); await t0.selectOption({ label: to.find((x) => /harbour-chat/.test(x)) ?? to[1] }); await sleep(300);
      const d = s.locator("#rt-def"); await scrollTo(d, 500, 300); const dop = await d.locator("option").allInnerTexts();
      await moveTo(d); await d.selectOption({ label: dop.find((x) => /support-chat/.test(x)) ?? dop[1] }); await sleep(300);
      fact("routeform", await text(s).then((t) => t.slice(0, 900)));
      await click(s.getByRole("button", { name: "Save route" }), 800);
      fact("route", await text(page.locator("main")).then((t) => t.slice(0, 1600)));
      await moveTo(page.getByText("route/harbour").first());
    },
    cache: async () => {
      await go(SA + "/gateway?tab=caching");
      await tid("cache-saved").waitFor();
      fact("cache", await text(page.locator("main")).then((t) => t.slice(0, 700)));
      await moveTo(page.getByText("Cache hit rate", { exact: true }).first()); await sleep(500);
      await moveTo(tid("cache-saved"));
    },
    ask: async () => {
      await top(); await switchTo("dev@harbourbank.test");
      await go(RM + "/capacity?tab=pipeline");
      await click(page.getByRole("button", { name: "Add demand" }), 500);
      const s = page.getByRole("dialog", { name: "Add demand" });
      await type(s.locator("#dname"), "Harbour training nodes");
      await s.locator("#dgpu").selectOption("H200"); await moveTo(s.locator("#dgpu"));
      await s.locator("#dcount").fill("8"); await moveTo(s.locator("#dcount")); await sleep(300);
      await click(s.getByRole("button", { name: "Save", exact: true }), 800);
      const row = page.locator('[data-testid="pipeline-row"]', { hasText: "Harbour training nodes" });
      fact("asked", await text(row));
      await moveTo(row);
    },
    approve: async () => {
      await switchTo("admin@harbourbank.test");
      await go(RM + "/capacity?tab=pipeline");
      const row = page.locator('[data-testid="pipeline-row"]', { hasText: "Harbour training nodes" });
      await click(row.getByRole("button", { name: "Approve" }), 800);
      fact("approved", await text(row));
      await moveTo(row.getByText(/approved/).first()); await sleep(1500);
    },
    quota: async () => {
      await go(RM + "/settings?tab=project");
      const q = page.locator("#pq-quota"); await scrollTo(q, 300, 400);
      const cur = Number(await q.inputValue()); fact("quota-before", String(cur));
      await moveTo(q); await q.click(); await page.keyboard.press("Control+A"); await q.pressSequentially(String(cur + 8), { delay: 50 });
      await click(page.getByRole("button", { name: "Save quota" }), 800);
      fact("quota", await text(tid("settings-quota-saved")));
      await moveTo(tid("settings-quota-saved"));
    },
    more: async () => {
      await go(RM + "/bare-metal?tab=servers");
      await click(page.getByRole("button", { name: "Order servers" }).first(), 400);
      const s = page.getByRole("dialog", { name: "Order bare-metal servers" });
      await type(s.locator("#bmname"), "harbour-train-2");
      await s.locator("#bmgpu").selectOption("H200"); await moveTo(s.locator("#bmgpu")); await sleep(300);
      await click(s.getByRole("button", { name: "Order", exact: true }), 1000);
      await page.keyboard.press("Escape"); await settle();
      fact("more", await text(page.getByRole("table", { name: "Bare-metal allocations" })));
      await moveTo(page.getByRole("table", { name: "Bare-metal allocations" }).getByRole("row", { name: /harbour-train-2/ }));
    },
    outcome: async () => {
      // The contract's project table reads the quota afresh (the settings summary keeps the value from sign-in).
      await go(RM + "/capacity?tab=contract");
      const row = page.getByRole("row", { name: /^risk-models/ }).first();
      await scrollTo(row, 400, 600);
      fact("scale-outcome", await text(row));
      await moveTo(row);
    },
  };
};
