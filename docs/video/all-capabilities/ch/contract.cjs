// 1. Contract sign-off and allocated capacity: the org admin signs in, follows the Projects banner to Capacity,
// Contract and capacity, walks the status, tiles, tables and terms, then accepts, signs and verifies.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top } = X;
  const tid = (t) => page.locator(`[data-testid="${t}"]`).first();
  return {
    prep: async () => {
      await page.evaluate(() => window.localStorage.setItem("console.guide", "closed"));
      const c = await X.api("GET", "/v1/platform/contract");
      fact("seed", JSON.stringify({ signed: !!c.sign_off, order: c.order && c.order.order_ref }));
    },
    signin: async () => {
      await moveTo(page.getByText("admin@harbourbank.test", { exact: true })); await sleep(1000);
      await click(page.locator("li", { hasText: "admin@harbourbank.test" }).getByRole("button", { name: "Sign in" }), 800);
      await page.getByRole("heading", { name: /projects/i }).first().waitFor({ timeout: 15000 }); await settle();
      fact("banner", await text(tid("projects-contract-banner")));
      await moveTo(tid("projects-contract-banner")); await sleep(1500);
      await moveTo(tid("projects-contract-banner").getByRole("link", { name: "Review and sign" }));
    },
    open: async () => {
      await click(tid("projects-contract-banner").getByRole("link", { name: "Review and sign" }), 1000);
      await tid("contract-status").waitFor({ timeout: 10000 });
      fact("url", page.url());
      fact("status", await text(tid("contract-status")));
      await moveTo(page.getByRole("tab", { name: "Contract and capacity" }).or(page.getByText("Contract and capacity", { exact: true })).first()); await sleep(1500);
      await moveTo(tid("contract-status"));
    },
    tiles: async () => {
      for (const k of ["committed", "reserved", "allocated", "unallocated", "inuse"]) {
        fact(`tile-${k}`, await text(tid(`contract-tile-${k}`)));
        await moveTo(tid(`contract-tile-${k}`)); await sleep(k === "committed" ? 2600 : 1700);
      }
    },
    tables: async () => {
      fact("pools", await text(tid("contract-pools")));
      fact("projects", await text(tid("contract-projects")));
      await moveTo(tid("contract-pools").getByRole("row").nth(1)); await sleep(2500);
      await moveTo(tid("contract-pools").getByRole("row").nth(2)); await sleep(2500);
      for (let i = 1; i <= 4; i++) { await moveTo(tid("contract-projects").getByRole("row").nth(i)); await sleep(1300); }
    },
    terms: async () => {
      const t = tid("contract-terms");
      await click(t.getByRole("button", { name: /Terms of the order/ }), 600);
      await scrollTo(t, 330, 700);
      fact("terms", await text(t));
      for (const n of ["Services", "Tenancy", "Sovereignty", "Billing mode"]) { await moveTo(t.getByText(n, { exact: true })); await sleep(1300); }
    },
    sign: async () => {
      await top(); await sleep(400);
      await click(page.getByRole("button", { name: "Accept contract" }), 1500);
      fact("confirm", await text(tid("contract-status")));
      await click(page.getByRole("button", { name: "Confirm and sign" }), 1000);
      await tid("contract-verify").waitFor({ timeout: 10000 });
      fact("signed", await text(tid("contract-status")));
      await moveTo(tid("contract-status").getByText(/Signed by/));
    },
    verify: async () => {
      await click(page.getByRole("button", { name: "Verify signature" }), 600);
      await tid("contract-verified").waitFor({ timeout: 10000 });
      fact("verified", await text(tid("contract-verified")));
      await moveTo(tid("contract-verified"));
    },
  };
};
