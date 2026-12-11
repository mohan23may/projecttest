// 3. Rent bare metal (my-lab): pick a GPU type and term, the signed acceptance, capacity and a reservation for a
// window, the capacity ledger, and scheduling through the queue (platform-lab) with its cohort.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids, type } = X;
  const { tid } = require("./lib.cjs")(X);
  const ML = `/p/${ids["my-lab"]}`, PL = `/p/${ids["platform-lab"]}`;
  const sheet = () => page.getByRole("dialog").first();
  return {
    prep: async () => { await X.clockAt(30); await require("./prep.cjs")(X, ML + "/bare-metal?tab=servers"); },
    order: async () => {
      await click(page.getByRole("button", { name: "Order servers" }).first(), 400);
      const s = page.getByRole("dialog", { name: "Order bare-metal servers" });
      await type(s.locator("#bmname"), "harbour-train");
      await moveTo(s.locator("#bmgpu")); fact("skus", (await s.locator("#bmgpu option").allInnerTexts()).join("|"));
      await s.locator("#bmgpu").selectOption("H100"); await sleep(500);
      await moveTo(s.locator("#bmimage")); await s.locator("#bmimage").selectOption({ index: 1 }); await sleep(400);
      await moveTo(s.locator("#bmterm")); await s.locator("#bmterm").selectOption("reserved"); await sleep(400);
      await s.locator("#bmmonths").fill("3"); await moveTo(s.locator("#bmmonths"));
      fact("order", await text(s));
      await click(s.getByRole("button", { name: "Order", exact: true }), 1200);
      fact("alloc", await text(sheet()).then((t) => t.slice(0, 400)));
    },
    accept: async () => {
      const s = sheet();
      await moveTo(s.getByRole("table", { name: "Hosts" })); await sleep(400);
      await click(s.getByRole("button", { name: "Acceptance report" }), 400);
      await click(s.getByRole("button", { name: "Verify signature" }), 600);
      fact("acc", await text(s.locator("div.rounded-md").last()).then((t) => t.slice(0, 300)));
      await moveTo(s.getByTestId("bm-key-status"));
    },
    listed: async () => {
      await page.keyboard.press("Escape"); await settle();
      fact("list", await text(page.getByRole("table", { name: "Bare-metal allocations" })));
      await moveTo(page.getByRole("table", { name: "Bare-metal allocations" }).getByRole("row").nth(1));
    },
    capacity: async () => {
      await go(ML + "/capacity?tab=quotas");
      fact("quotas", await text(page.locator("main")).then((t) => t.slice(0, 700)));
      await moveTo(page.getByText("Quota by GPU type", { exact: true }).first()); await sleep(500);
      await moveTo(page.getByRole("table", { name: "Holdings by region" }));
    },
    reserve: async () => {
      const f = page.locator("#rgpu");
      await scrollTo(f, 300, 600);
      await moveTo(f); await f.selectOption("H100"); await sleep(300);
      const n = page.locator("#rgpus"); await moveTo(n); await n.fill("8"); await sleep(300);
      const m = page.locator("#rmonths"); if (await m.count()) { await moveTo(m); await m.fill("3"); await sleep(300); }
      const st = page.locator("#rstart"); await moveTo(st); const o = (await st.locator("option").allInnerTexts())[1]; await st.selectOption({ label: o }); await sleep(300);
      await click(page.getByRole("button", { name: "Reserve", exact: true }), 1200);
      fact("reserved", await text(page.locator("main")).then((t) => t.slice(0, 1500)));
      await moveTo(page.getByText(/Committed|Reserved/).first());
    },
    ledger: async () => {
      await go(ML + "/capacity?tab=contract");
      fact("ledger", await text(page.locator("main")).then((t) => t.slice(0, 1600)));
      for (const k of ["reserved", "allocated", "inuse"]) { await moveTo(tid(`contract-tile-${k}`)); await sleep(500); }
      await scrollTo(tid("contract-inuse-projects"), 300, 500);
      await moveTo(tid("contract-inuse-projects"));
    },
    job: async () => {
      await go(PL + "/fine-tune?tab=templates");
      await moveTo(tid("template-request")); await sleep(400);
      await click(page.getByRole("button", { name: "Run", exact: true }), 1000);
      fact("job", await text(page.locator("main")).then((t) => t.slice(0, 1400)));
      await moveTo(page.getByText("ddp-run").last());
    },
    queue: async () => {
      await go(PL + "/workloads?tab=queues");
      fact("queue", await text(page.locator("main")).then((t) => t.slice(0, 700)));
      await moveTo(page.getByText("Admitted", { exact: true }).first()); await sleep(500);
      await click(page.getByRole("button", { name: /Show .*manifests/ }), 500);
      const pre = page.locator("pre").first();
      fact("cohort", (await text(pre)).match(/cohort: \S+/)?.[0] ?? "none");
      await scrollTo(pre.getByText(/cohort/).first(), 400, 500);
      await moveTo(pre.getByText(/cohort/).first());
    },
    outcome: async () => {
      await go(ML + "/capacity?tab=quotas");
      const r = page.getByRole("table", { name: "Reservations" });
      await scrollTo(page.getByText("Reservations", { exact: true }).last(), 300, 600);
      fact("bm-outcome", await text(page.locator("main")).then((t) => t.slice(0, 1500)));
      await moveTo(page.getByText(/1 Jan/).last());
    },
  };
};
