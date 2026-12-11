// 1. Organisation: the contract and the allocated GPU capacity, its sign-off and signing key, the terms of the order
// (services, tenancy, sovereignty, billing mode) and the regions with the organisation's sovereign setting.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids } = X;
  const { tid } = require("./lib.cjs")(X);
  const SA = `/p/${ids["support-assistant"]}`;
  return {
    prep: async () => {
      await page.evaluate(() => window.localStorage.setItem("console.guide", "closed"));
      await X.signIn("admin@harbourbank.test");
      await go(SA + "/capacity?tab=contract"); await tid("contract-status").waitFor();
    },

    contract: async () => {
      for (const k of ["committed", "allocated", "unallocated"]) { fact(`tile-${k}`, await text(tid(`contract-tile-${k}`))); await moveTo(tid(`contract-tile-${k}`)); await sleep(400); }
    },

    sign: async () => {
      await click(page.getByRole("button", { name: "Accept contract" }), 500);
      await click(page.getByRole("button", { name: "Confirm and sign" }), 500);
      await tid("contract-verify").waitFor();
      await click(page.getByRole("button", { name: "Verify signature" }), 500);
      await tid("contract-key-status").waitFor();
      fact("signed", await text(tid("contract-status")) + " / " + await text(tid("contract-key-history")));
      await moveTo(tid("contract-key-status"));
    },
    terms: async () => {
      const t = page.getByText("Terms of the order", { exact: true }).first();
      await scrollTo(t, 300, 700);
      await click(t, 500);
      await scrollTo(t, 200, 500);
      fact("terms", await text(page.locator("main")).then((x) => x.slice(x.indexOf("Terms of the order"), x.indexOf("Terms of the order") + 400)));
      for (const k of ["Tenancy", "Sovereignty", "Billing mode"]) { await moveTo(page.getByText(k, { exact: true }).first()); await sleep(500); }
    },
    regions: async () => {
      await go(SA + "/capacity?tab=regions");
      fact("regions", await text(page.locator("main")).then((x) => x.slice(0, 900)));
      await moveTo(page.getByRole("table").first()); await sleep(500);
      await moveTo(page.getByText("Sovereign settings", { exact: true }).first()); await sleep(400);
      await moveTo(page.getByText("Organisation", { exact: true }).first());
    },
    outcome: async () => {
      await go(SA + "/capacity?tab=contract"); await tid("contract-status").waitFor();
      await moveTo(tid("contract-status")); await sleep(500);
      await moveTo(tid("contract-tile-unallocated"));
    },
  };
};
