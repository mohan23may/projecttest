// E. Insights
const prep = require("./prep.cjs");
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, mScroll, top, go, ids, type, kpi } = X;
  const SA = `/p/${ids["support-assistant"]}`, RM = `/p/${ids["risk-models"]}`;
  const slo = page.locator("#slo-edit").locator("xpath=following-sibling::div[1]");
  return {
    prep: async () => { await prep(X, SA + "/gateway?tab=overview"); },
    traffic: async () => {
      fact("ov", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Traffic"), t.indexOf("Requests per day"))));
      await scrollTo(page.getByText("Traffic", { exact: true }).first(), 100);
      await moveTo(page.getByText("Time to first token", { exact: true }).first()); await sleep(1200);
      await moveTo(page.getByText("Error rate", { exact: true }).first());
    },
    latency: async () => {
      await scrollTo(page.getByText("Latency and goodput", { exact: true }).first(), 90);
      fact("lat", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Latency and goodput"), t.indexOf("Latency and goodput") + 700)));
      await moveTo(page.getByText("Goodput", { exact: true }).first()); await sleep(1500);
      await moveTo(page.getByText("Inter-token latency p95", { exact: true }).first());
    },
    slo: async () => {
      await scrollTo(page.getByText("Service-level objectives").first(), 150);
      fact("slo0", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Service-level objectives"), t.indexOf("Service-level objectives") + 600)));
      await moveTo(slo.locator("select").first()); await slo.locator("select").first().selectOption("tier"); await sleep(300);
      await moveTo(slo.locator("select").nth(1)); await slo.locator("select").nth(1).selectOption("priority"); await sleep(300);
      await moveTo(slo.locator("input").nth(0)); await slo.locator("input").nth(0).fill("500");
      await moveTo(slo.locator("input").nth(1)); await slo.locator("input").nth(1).fill("30");
      await click(slo.getByRole("button", { name: "Save" }), 1000);
      fact("slo1", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Latency and goodput"), t.indexOf("Latency and goodput") + 400) + " || " + t.slice(t.indexOf("Service-level objectives"), t.indexOf("Service-level objectives") + 600)));
      await moveTo(page.getByText(/Tier: Priority/).first());
    },
    util: async () => {
      await go(RM + "/utilisation");
      fact("util", await text(page.locator("main")).then((t) => t.slice(0, 1800)));
      await moveTo(page.getByText("Utilisation", { exact: true }).first()); await sleep(1200);
      await moveTo(page.getByText("Idle cost (USD)", { exact: true }).first());
    },
    findings: async () => {
      await scrollTo(page.getByRole("table", { name: /Resources/ }).first(), 150);
      await moveTo(page.getByText("Health check", { exact: true }).first()); await sleep(1500);
      await moveTo(page.getByText("Rightsize", { exact: true }).first()); await sleep(1500);
      await moveTo(page.getByText("Release", { exact: true }).first());
    },
    resource: async () => {
      await click(page.getByRole("button", { name: "analyst-notebook" }), 800);
      fact("res", await text(page.locator("main")).then((t) => t.slice(0, 900)));
      await moveTo(page.getByText("GPUs now").first()); await sleep(1000);
      await moveTo(page.getByText("Hourly readings").first());
    },
    usage: async () => {
      await go(SA + "/usage?tab=usage");
      fact("usage", await text(page.locator("main")).then((t) => t.slice(0, 900)));
      await moveTo(page.getByText(/^Data as of/).first()); await sleep(1500);
      await moveTo(page.getByText("Spend (USD)").first()); await sleep(1200);
      await scrollTo(page.getByText("Spend by day").first(), 150);
      await click(page.getByRole("button", { name: "Table" }).first(), 600);
    },
    sku: async () => {
      await scrollTo(page.getByText("Spend by SKU").first(), 120);
      fact("sku", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Spend by SKU"), t.indexOf("Spend by SKU") + 900)));
      await moveTo(page.getByText("Spend by SKU").first()); await sleep(1500);
      await moveTo(page.getByText(/^Rate card/).first());
    },
    invoices: async () => {
      await go(SA + "/usage?tab=invoices");
      fact("inv", await text(page.locator("main")).then((t) => t.slice(0, 700)));
      await moveTo(page.getByText("Console total").first()); await sleep(1200);
      await moveTo(page.getByText("Invoice total").first()); await sleep(1200);
      await moveTo(page.getByText("Difference").first());
    },
    recon: async () => {
      await scrollTo(page.getByText("Daily reconciliation report").first(), 120);
      fact("recon", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Daily reconciliation report"), t.indexOf("Daily reconciliation report") + 800)));
      await moveTo(page.getByRole("table", { name: "Reconciliation runs" }));
    },
    access: async () => {
      await go(SA + "/settings?tab=project");
      fact("settings", await text(page.locator("main")).then((t) => t.slice(0, 900)));
      await moveTo(page.getByText("Monthly budget").first()); await sleep(1200);
      await moveTo(page.getByRole("table", { name: "Role bindings" }));
    },
    observability: async () => {
      await scrollTo(page.getByText("Services", { exact: true }).first(), 120);
      await moveTo(page.getByText("Observability", { exact: true }).last()); await sleep(1200);
      await moveTo(page.getByText("Security and audit", { exact: true }).last());
    },
    opkey: async () => {
      await go(RM + "/operator?view=fleet");
      await type(page.locator("#opkey"), "dev-operator-key", 20);
      await click(page.getByRole("button", { name: "Use key" }), 1000);
      fact("fleet", await text(page.locator("main")).then((t) => t.slice(0, 1500)));
      await moveTo(page.getByText("By pool").first());
    },
    fleet: async () => {
      await scrollTo(page.getByText("By tenant").first(), 150);
      await moveTo(page.getByText("By tenant").first()); await sleep(1500);
      await scrollTo(page.getByText("Token economics by pool").first(), 150);
      await moveTo(page.getByText("Token economics by pool").first());
    },
    weekly: async () => {
      await top();
      await click(page.getByRole("radio", { name: "Weekly report" }), 800);
      fact("weekly", await text(page.locator("main")).then((t) => t.slice(0, 1500)));
      await moveTo(page.getByText("Most idle tenants").first()); await sleep(1200);
      await moveTo(page.getByText("Open data centre alerts").first());
    },
    dc: async () => {
      await top();
      await click(page.getByRole("radio", { name: "Data centre" }), 800);
      await click(page.getByRole("button", { name: "syd1-h200-r1" }), 800);
      fact("rack", await text(page.locator("main")).then((t) => t.slice(0, 1500)));
      await moveTo(page.getByText("Elevation: syd1-h200-r1").first()); await sleep(1000);
      await click(page.getByRole("button", { name: "Sync from DCIM" }), 800);
      await moveTo(page.getByText(/^Synced: /).first());
      fact("sync", await text(page.getByText(/^Synced: /).first()));
    },
  };
};
