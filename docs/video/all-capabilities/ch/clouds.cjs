// 10. Inference clouds: the operator connects Fireworks AI (no key typed in: the connection names a secret), asks for
// Harbour Bank's access, a second person approves it, and Harbour Bank sees the external model on AI gateway -> Connect.
module.exports = (X) => {
  const { page, click, moveTo, sleep, fact, text, type, go, ids } = X;
  const SA = `/p/${ids["support-assistant"]}`;
  const acting = () => page.locator("#pv-name");
  const row = () => page.locator("tr", { hasText: "ext/fw/chat-large" }).first();
  return {
    prep: async () => {
      await require("./prep.cjs")(X, SA);
      await page.evaluate(() => { window.sessionStorage.setItem("console.operatorKey", "dev-operator-key"); window.sessionStorage.removeItem("console.operatorName"); });
      await go(SA + "/operator?view=providers");
    },
    connect: async () => {
      await page.getByRole("button", { name: "Connect a cloud" }).waitFor();
      await type(acting(), "partner.lead"); await sleep(500);
      await click(page.getByRole("button", { name: "Connect a cloud" }), 700);
      const sheet = page.getByRole("dialog");
      await moveTo(sheet.locator("#pv-kind")); await sheet.locator("#pv-kind").selectOption("fireworks"); await sleep(500);
      await type(sheet.locator("#pv-slug"), "fw");
      await sheet.locator("#pv-key").fill(""); await type(sheet.locator("#pv-key"), "PROVIDER_KEY_FIREWORKS");
      await type(sheet.locator("#pv-region"), "United States");
      await type(sheet.locator("#pv-models"), "accounts/example/models/chat-large as chat-large");
      fact("sheet", await text(sheet).then((t) => t.slice(0, 700)));
      await click(sheet.getByRole("button", { name: "Connect", exact: true }), 900);
      await row().waitFor();
      fact("row", await text(row()));
      await moveTo(row()); await sleep(600);
    },
    grant: async () => {
      await click(row(), 700);
      const sheet = page.getByRole("dialog");
      await click(sheet.getByRole("button", { name: "Check connection" }), 800);
      fact("check", await text(sheet.locator("[data-check]")));
      await moveTo(sheet.locator("#pv-org")); await sheet.locator("#pv-org").selectOption({ label: "Harbour Bank" }); await sleep(500);
      await click(sheet.getByRole("button", { name: "Ask for approval" }), 900);
      fact("customers", await text(sheet).then((t) => t.slice(0, 600)));
      await click(sheet.getByRole("button", { name: "Close", exact: true }).last(), 700);
    },
    approve: async () => {
      const pend = page.locator('[data-grant="Harbour Bank"]');
      await pend.waitFor();
      fact("pending", await text(pend));
      await moveTo(pend.getByRole("button", { name: "Approve" })); await sleep(700);
      await type(acting(), "commercial.director"); await sleep(800);
      await click(pend.getByRole("button", { name: "Approve" }), 900);
      fact("approved", await text(page.locator("main")).then((t) => t.slice(0, 900)));
      await moveTo(row());
    },
    customer: async () => {
      await go(SA + "/gateway?tab=connect");
      const ext = page.locator("[data-external-models]"); await ext.waitFor();
      await ext.scrollIntoViewIfNeeded(); await sleep(400);
      fact("external", await text(ext.locator("xpath=..")));
      await moveTo(ext); await sleep(800);
      await moveTo(page.getByText(/leave the operator's GPUs/)); await sleep(600);
    },
    call: async () => {
      await page.evaluate(() => window.scrollTo(0, 0)); await sleep(300);
      const sel = page.locator("main select").first();
      await moveTo(sel); await sel.selectOption("ext/fw/chat-large"); await sleep(800);
      fact("code", await text(page.locator("main pre").first()).then((t) => t.slice(0, 600)));
      await moveTo(page.locator("main pre").first()); await sleep(600);
    },
    outcome: async () => {
      await moveTo(page.locator("main pre").first());
    },
  };
};
