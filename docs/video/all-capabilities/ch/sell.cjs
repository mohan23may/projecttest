// 9. Commercial and Rafay: the commercial team proposes Harbour Bank's plan (offer, usage tiers, token commitment), a
// second person approves it, the customer sees the plan on Service tiers, and the screens Rafay provides are labelled.
module.exports = (X) => {
  const { page, click, moveTo, sleep, fact, text, type, go, ids } = X;
  const SA = `/p/${ids["support-assistant"]}`, RM = `/p/${ids["risk-models"]}`;
  const acting = () => page.getByLabel("Acting as (development only)");
  const row = () => page.locator("tr", { hasText: "Harbour Bank" }).first();
  return {
    prep: async () => {
      await require("./prep.cjs")(X, SA);
      await page.evaluate(() => { window.sessionStorage.setItem("console.operatorKey", "dev-operator-key"); window.sessionStorage.removeItem("console.operatorName"); });
      await go(SA + "/operator?view=commercial");
    },
    accounts: async () => {
      await row().waitFor();
      fact("accounts", await text(page.locator("main")).then((t) => t.slice(0, 700)));
      await type(acting(), "sales.lead"); await sleep(600);
      await moveTo(row()); await sleep(500);
    },
    propose: async () => {
      await click(row(), 700);
      const sheet = page.getByRole("dialog");
      await moveTo(sheet.getByLabel("Offer")); await sheet.getByLabel("Offer").selectOption("growth"); await sleep(500);
      await click(sheet.getByLabel(/Background/), 400);
      const c = sheet.getByLabel("Monthly token commitment (millions)"); await moveTo(c); await c.fill("500"); await sleep(400);
      fact("sheet", await text(sheet).then((t) => t.slice(0, 600)));
      await click(sheet.getByRole("button", { name: "Send for approval" }), 900);
    },
    approve: async () => {
      const pend = page.locator('[data-pending="Harbour Bank"]');
      await pend.waitFor();
      fact("pending", await text(pend));
      await moveTo(pend.getByRole("button", { name: "Approve" })); await sleep(700);
      await type(acting(), "commercial.director"); await sleep(800);
      await click(pend.getByRole("button", { name: "Approve" }), 900);
      fact("approved", await text(row()));
      await moveTo(row());
    },
    plan: async () => {
      await go(SA + "/gateway?tab=tiers");
      const p = page.locator("[data-commercial-plan]"); await p.waitFor();
      fact("plan", await text(p));
      await moveTo(p); await sleep(600);
      await moveTo(page.getByText("Not in your plan").first());
    },
    rafay: async () => {
      await go(RM + "/clusters");
      const n = page.locator("[data-rafay-screen]"); await n.waitFor();
      fact("rafay", await text(n));
      await moveTo(page.getByTitle("Rafay screens").first()); await sleep(700);
      await moveTo(n);
    },
    outcome: async () => {
      await moveTo(page.locator("[data-rafay-screen]"));
    },
  };
};
