// F. Predictability: the pipeline, the forecast against supply, its recommendations, regions (support-assistant)
const prep = require("./prep.cjs");
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids, type, need } = X;
  const SA = `/p/${ids["support-assistant"]}`;
  const tab = (n) => page.getByRole("tab", { name: n, exact: true }).first();
  const tid = (t) => page.locator(`[data-testid="${t}"]`).first();
  const row = (n) => page.getByRole("row", { name: new RegExp(n) }).first();
  return {
    // the clock moves 30 minutes on, as in chapter A, so platform-lab's lab-k8s has finished provisioning and is metered
    prep: async () => { await X.clockAt(30); await prep(X, SA + "/capacity?tab=pipeline"); },
    pipeline: async () => {
      await click(page.getByRole("radio", { name: "All projects" }), 400);
      fact("pipeline", await text(tid("pipeline-table")));
      await need("Evaluation cluster", "support-chat expansion", "Quarterly model retraining", "Fraud detection model");
      await moveTo(page.getByText(/GPU work that is planned but not running yet/)); await sleep(3500);
      await moveTo(row("Evaluation cluster").getByText("Evaluation cluster", { exact: true })); await sleep(1500);
      await moveTo(row("Evaluation cluster").getByText(/committed/)); await sleep(4000);
      await moveTo(row("support-chat expansion").getByText("support-chat expansion", { exact: true })); await sleep(1500);
      await moveTo(row("support-chat expansion").getByText(/approved/)); await sleep(3800);
      await moveTo(row("Quarterly model retraining").getByText("Quarterly model retraining", { exact: true })); await sleep(1500);
      await moveTo(row("Quarterly model retraining").getByText(/proposed/)); await sleep(3800);
      await moveTo(row("Fraud detection model").getByText(/idea/));
    },
    weights: async () => {
      await click(page.getByRole("button", { name: "About the pipeline" }), 300);
      await moveTo(page.getByRole("tooltip").getByText(/The forecast weights each item by its likelihood/)); await sleep(2500);
      await moveTo(row("support-chat expansion").getByRole("button", { name: "Commit" }));
    },
    add: async () => {
      await click(page.getByRole("button", { name: "Add demand" }), 500);
      await type(page.locator("#dname"), "Document scanning batch", 30);
      await moveTo(page.locator("#dkind")); await page.locator("#dkind").selectOption({ label: "Batch" }); await sleep(300);
      await moveTo(page.locator("#dgpu")); await page.locator("#dgpu").selectOption({ label: "H100" }); await sleep(300);
      { const q = page.locator("#dcount"); await moveTo(q); await q.click(); await page.keyboard.press("Control+A"); await q.pressSequentially("2", { delay: 40 }); }
      await page.locator("#dstart").fill("2027-02"); await moveTo(page.locator("#dstart")); await sleep(300);
      { const q = page.locator("#dmonths"); await moveTo(q); await q.click(); await page.keyboard.press("Control+A"); await q.pressSequentially("2", { delay: 40 }); }
      await moveTo(page.locator("#dstage")); await sleep(400); await moveTo(page.locator("#dlike")); await sleep(600);
      await click(page.getByRole("button", { name: "Save", exact: true }), 800);
      fact("added", await text(row("Document scanning batch")));
      await moveTo(row("Document scanning batch").getByText(/proposed/));
    },
    forecast: async () => {
      await click(tab("Forecast"), 900);
      await moveTo(page.getByRole("radio", { name: "Likely" })); await sleep(1700);
      await moveTo(page.locator("#forecast-horizon")); await sleep(1500);
      await moveTo(page.getByRole("radio", { name: "H200" })); await sleep(1800);
      fact("shortfall", await text(tid("forecast-shortfall")));
      await need("H200 runs short from Jan 2027 in au-syd-1", "P50 demand 32.4 GPUs (P90 34) against a supply of 32", "9 more GPUs needed at the peak in Feb 2027", "short in 5 of the months shown");
      await moveTo(tid("forecast-shortfall"));
    },
    chart: async () => {
      const c = tid("forecast-chart");
      await scrollTo(c, 70, 800);
      fact("chart", await text(c));
      await moveTo(c.getByText("P50 demand", { exact: true })); await sleep(1300);
      await moveTo(c.getByText("P50 to P90", { exact: true })); await sleep(1300);
      await moveTo(c.getByText("Committed only", { exact: true })); await sleep(1300);
      await moveTo(c.getByText(/^Supply \(reserved/)); await sleep(1300);
      await moveTo(c.getByText(/Feb ’27/).first());
    },
    table: async () => {
      await click(page.getByRole("button", { name: "Show table" }), 700);
      const c = tid("forecast-chart");
      fact("table", await text(c));
      await need("Feb 2027 26 14.4 40.4 50 26 0 32 32 -8.4 short");
      await moveTo(c.getByRole("row", { name: /Jan 2027/ })); await sleep(2000);
      await moveTo(c.getByRole("row", { name: /Feb 2027/ })); await sleep(2500);
      await click(page.getByRole("button", { name: "Show chart" }), 400);
    },
    scenario: async () => {
      await top();
      await click(page.getByRole("radio", { name: "Committed" }), 900);
      fact("committed", (await page.locator('[data-testid="forecast-shortfall"]').count()) ? await text(tid("forecast-shortfall")) : "no shortfall");
      await moveTo(tid("forecast-chart")); await sleep(1500);
      await click(page.getByRole("radio", { name: "All ideas" }), 900);
      fact("allideas", await text(tid("forecast-shortfall")));
      await click(page.getByRole("radio", { name: "Likely" }), 600);
    },
    contrib: async () => {
      const c = tid("forecast-contributors");
      await scrollTo(c, 90, 900);
      fact("contrib", await text(c));
      await moveTo(c.getByRole("row", { name: /platform-lab/ })); await sleep(1500);
      await moveTo(c.getByRole("row", { name: /support-chat expansion/ }));
    },
    quota: async () => {
      const r = tid("forecast-rec-raise-quota-h200");
      await scrollTo(r, 90, 900);
      await moveTo(r.getByText(/^Raise the H200 quota/)); await sleep(1500);
      // the rest of the why (and the assumptions) sit behind the card's Why button
      await click(r.getByRole("button", { name: "Why", exact: true }), 300);
      fact("quota", await text(r));
      await moveTo(r.getByText(/A quota is a limit, not a charge/).first());
    },
    reserve: async () => {
      const r = tid("forecast-rec-reserve-h200");
      await click(r.getByRole("button", { name: "Why", exact: true }), 300);
      fact("reserve", await text(r));
      await need("102,200.00 USD on demand against 81,760.00 USD committed", "pays off from 23,360 of them");
      await moveTo(r.getByText(/^Reserve 8 x H200/)); await sleep(1500);
      await moveTo(r.getByText(/Rule: reserve/)); await sleep(3500);
      await moveTo(r.getByText(/81,760\.00 USD for 5 months/).first());
    },
    alts: async () => {
      const a = tid("forecast-rec-release-idle-h200"), b = tid("forecast-rec-reserve-h100");
      await click(b.getByRole("button", { name: "Why", exact: true }), 300);
      fact("alts", (await text(a)) + " || " + (await text(b)));
      await moveTo(a.getByText(/rightsize frees 6/)); await sleep(2500);
      await moveTo(b.getByText(/no reserved H100 price/).first());
    },
    usethis: async () => {
      await click(tid("forecast-use-this"), 1200);
      fact("draft", await text(page.locator("main")).then((t) => t.slice(t.indexOf("Reserve capacity"), t.indexOf("Reserve capacity") + 400)));
      fact("url", page.url().replace(/draft=.*/, "draft=…"));
      fact("form", await page.locator("main select, main input").evaluateAll((els) => els.map((e) => e.tagName === "SELECT" ? e.options[e.selectedIndex]?.text : e.value).join(" | ")));
      await moveTo(page.getByText(/The assistant filled in the fields marked/)); await sleep(2000);
      await moveTo(page.getByText("Suggested by assistant").nth(2)); await sleep(1500);
      await moveTo(page.getByRole("button", { name: "Reserve", exact: true }));
    },
    regions: async () => {
      await go(SA + "/capacity?tab=regions");
      fact("regions", await text(page.locator("main")).then((t) => t.slice(0, 700)));
      await moveTo(page.getByRole("table", { name: "Regions" }).getByText(/kr-sel-1/)); await sleep(1500);
      await moveTo(page.getByText("Sovereign settings", { exact: true }));
    },
    assistant: async () => {
      await go(SA + "/capacity?tab=forecast");
      await click(page.getByRole("button", { name: /^Assistant/ }).first(), 600);
      const panel = page.getByRole("complementary", { name: "Assistant" });
      await type(panel.locator("#assistant-intent"), "Will we have enough H200s for the projects in the pipeline?", 22);
      await click(panel.getByRole("button", { name: /^Plan/ }).first(), 1200);
      await panel.getByText(/step 4 of 6/).first().waitFor({ timeout: 10000 }).catch(() => undefined);
      fact("asst", await text(panel).then((t) => t.slice(0, 700)));
      await moveTo(panel.getByText(/step 4 of 6/).first()); await sleep(2500);
      await moveTo(panel.getByText(/^Run the forecast/).first()); await sleep(2000);
      await moveTo(panel.getByText("Recommended").first());
    },
  };
};
