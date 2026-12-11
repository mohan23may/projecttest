// 8. Cost and governance: usage from the metering service, amounts from the billing service with the invoice check,
// the rate card by role, and the history of each key (API keys and the contract's signing keys).
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids } = X;
  const { tid, switchTo } = require("./lib.cjs")(X);
  const SA = `/p/${ids["support-assistant"]}`;
  return {
    prep: async () => { await require("./prep.cjs")(X, SA + "/usage"); },
    usage: async () => {
      fact("usage", await text(page.locator("main")).then((t) => t.slice(0, 600)));
      await moveTo(page.getByText(/^Data as of/).first()); await sleep(500);
      for (const k of ["GPU-hours", "Tokens"]) { await moveTo(page.getByText(k, { exact: true }).first()); await sleep(500); }
    },
    invoice: async () => {
      await click(page.getByRole("tab", { name: "Invoices and reconciliation" }).or(page.getByRole("link", { name: "Invoices and reconciliation" })).first(), 800);
      fact("invoice", await text(page.locator("main")).then((t) => t.slice(0, 900)));
      for (const k of ["Console total", "Invoice total", "Difference"]) { await moveTo(page.getByText(k, { exact: true }).first()); await sleep(500); }
    },
    ratecard: async () => {
      await go(SA + "/usage");
      const rc = page.getByText("Rate card", { exact: true }).first();
      await scrollTo(rc, 160, 900);
      const rt = page.getByRole("table", { name: "Rate card" });
      await moveTo(rt.getByRole("row").nth(1)); await sleep(600);
      // The rate card is paged; page on to the GPU-hour and node-hour rows a bare-metal and platform customer pays.
      const nx = rt.locator("xpath=following::button[normalize-space()='Next'][1]");
      const g = rt.getByRole("row").filter({ hasText: /^(gpu|node)\.H[12]00\./ });
      for (let i = 0; i < 8 && !(await g.count()); i++) { await click(nx, 500); }
      fact("ratecard", (await g.allInnerTexts()).map((x) => x.replace(/\s+/g, " ")).join(" | "));
      if (await g.count()) { await scrollTo(g.first(), 200, 900); await moveTo(g.first()); await sleep(800); await moveTo(g.last()); }
    },
    keys: async () => {
      await go(SA + "/gateway?tab=keys");
      fact("keys", await text(page.getByRole("table", { name: "API keys" })));
      await moveTo(page.getByRole("table", { name: "API keys" }).getByRole("row").nth(1)); await sleep(500);
      await go(SA + "/capacity?tab=contract");
      await click(page.getByRole("button", { name: "Verify signature" }), 600);
      await tid("contract-key-history").waitFor();
      fact("keyhistory", await text(tid("contract-key-history")));
      await moveTo(tid("contract-key-history"));
    },
    hidden: async () => {
      await switchTo("app@harbourbank.test");
      await go(SA + "/usage");
      await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
      fact("hidden", await text(tid("rate-card-hidden")));
      await moveTo(tid("rate-card-hidden"));
    },
    outcome: async () => {
      await moveTo(page.getByText(/rate card is shown/).first());
    },
  };
};
