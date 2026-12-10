// G. The platform assistant end to end (risk-models), started from the Projects page
module.exports = (X) => {
  const { page, click, moveTo, moveXY, sleep, settle, fact, text, go, ids, api } = X;
  const panel = page.getByRole("complementary", { name: "Assistant" });
  const scroller = () => panel.locator("div.overflow-y-auto").first();
  const pScroll = async (loc, y = 120, ms = 900) => {
    const l = loc.first(); try { await l.waitFor({ timeout: 8000 }); } catch { console.log("PSCROLL missing", String(loc)); return; }
    const bb = await l.boundingBox(); if (!bb) return;
    const dy = bb.y - y, steps = Math.max(1, Math.round(ms / 30));
    const el = await scroller().elementHandle();
    for (let i = 0; i < steps; i++) { await el.evaluate((e, d) => e.scrollBy(0, d), dy / steps); await sleep(30); }
    await sleep(200);
  };
  const step = (re) => panel.getByRole("button", { name: re });
  const option = (re) => panel.locator('[data-testid="assistant-option"]', { has: page.getByRole("heading", { name: re }) });
  return {
    prep: async () => {
      await page.evaluate(() => window.localStorage.setItem("console.guide", "closed"));
      await require("./prep.cjs").signContract(X);
      await X.signIn("admin@harbourbank.test");
      const risk = ids["risk-models"];
      const plan = await api("POST", "/v1/assistant/plan", { project_id: risk, intent: "I'm onboarding my risk data into the clusters", page: "" });
      const st = (id) => plan.steps.find((s) => s.id === id);
      const opts = (id) => st(id).options.map((o) => ({ t: o.title, r: o.recommended, a: o.cost.amount, u: o.cost.unit, why: o.why, risk: o.risk.level }));
      fact("plan", JSON.stringify({ pos: plan.position.text, sum: plan.summary, steps: plan.steps.map((s) => s.id + ":" + s.status + ":" + s.reason), cap: opts("capacity"), region: opts("region"), data: opts("data"), ins: plan.insights.map((i) => i.severity + ":" + i.text) }));
    },
    start: async () => {
      await moveTo(page.getByText("Ask the assistant", { exact: true })); await sleep(1500);
      await moveTo(page.locator("select").first()); await sleep(1000);
      await click(page.getByRole("button", { name: "I'm onboarding my risk data into the clusters" }), 1200);
      await page.getByText(/step 1 of 6/i).first().waitFor({ timeout: 10000 }).catch(() => undefined);
      await moveTo(page.locator('[data-testid="assistant-position"]'));
      fact("pos", await text(page.locator('[data-testid="assistant-position"]')));
    },
    stepper: async () => {
      await pScroll(step(/Hold the GPU capacity/), 140, 1000);
      await moveTo(step(/Choose the cluster and scheduler/)); await sleep(3000);
      await pScroll(panel.getByRole("heading", { name: "Worth knowing" }), 160, 1000);
      // the panel shows the top three insights; the rest sit behind "Show N more"
      const more = panel.getByRole("button", { name: /^Show \d+ more$/ });
      if (await more.count()) await click(more, 300);
      await moveTo(panel.getByText(/risk-train: 1 Xid/)); await sleep(2000);
      await moveTo(panel.getByText(/is classified confidential: keep/));
    },
    sov: async () => {
      await pScroll(option(/Sovereign Australian region/), 110, 1200);
      await moveTo(option(/Sovereign Australian region/).getByText("Recommended")); await sleep(2500);
      await moveTo(option(/Sovereign Australian region/).getByText(/no uplift/)); await sleep(2500);
      await pScroll(option(/Shared default region/), 300, 900);
      // the risk text sits behind the card's Risk button
      await click(option(/Shared default region/).getByRole("button", { name: "Risk", exact: true }), 300);
      await moveTo(option(/Shared default region/).getByText(/could be placed outside/));
    },
    goto: async () => {
      await pScroll(step(/Decide where the data may live/), 140, 800);
      await click(panel.getByRole("button", { name: "Go to step" }).first(), 1200);
      await moveTo(page.locator('[data-suggested="true"]').first()); await sleep(2500);
      await moveTo(page.locator('[data-testid="assistant-draft"]'));
    },
    commit: async () => {
      await sleep(800);
      await click(page.getByRole("button", { name: "Make project sovereign", exact: true }).first(), 600);
      await page.locator('[data-testid="assistant-done"]').waitFor({ timeout: 10000 }).catch(() => undefined);
      await moveTo(page.getByText(/^Committed\./).first()); await sleep(2500);
      await moveTo(page.locator('[data-testid="assistant-done"]'));
      fact("done", await text(page.locator('[data-testid="assistant-done"]')));
    },
    capacity: async () => {
      const h2 = option(/On-demand H200/);
      await pScroll(h2, 110, 1000);
      await moveTo(h2.getByText("Recommended")); await sleep(1000);
      // the rest of the why and the cost basis sit behind the card's Why button
      await click(h2.getByRole("button", { name: "Why", exact: true }), 300);
      await moveTo(h2.getByText(/Rule: reserve/)); await sleep(4500);
      await pScroll(h2.getByText(/USD for 3 months at your use/).first(), 330, 900);
      await moveTo(h2.getByText(/USD for 3 months at your use/).first()); await sleep(3000);
      await moveTo(h2.getByText(/assumed/).first());
      fact("h2", await text(h2));
    },
    data: async () => {
      await click(step(/Bring the data in/), 500);
      await pScroll(step(/Bring the data in/), 110, 800);
      const fin = option(/^Finish the upload of/);
      await pScroll(fin, 130, 800);
      await moveTo(fin.getByText("Recommended")); await sleep(2500);
      await pScroll(step(/Bring the data in/), 110, 700);
      await click(panel.getByRole("button", { name: "Go to step" }).first(), 1200);
      await moveTo(page.getByText("Finish an upload", { exact: true }).first()); await sleep(1000);
      await moveTo(page.getByText(/^s3:\/\/console-datasets/).first());
    },
    check: async () => {
      await click(page.getByRole("button", { name: "Check upload" }), 900);
      await moveTo(page.getByText(/Nothing has been uploaded to the dataset's location yet/).first()); await sleep(2500);
      await click(page.getByRole("button", { name: "Cancel", exact: true }), 500);
    },
    ask: async () => {
      await pScroll(step(/Hold the GPU capacity/), 120, 800);
      await click(step(/Hold the GPU capacity/), 400);
      await pScroll(panel.getByRole("heading", { name: "Ask" }), 140, 1000);
      await click(panel.getByRole("button", { name: "Which option?" }), 600);
      await moveTo(page.locator('[data-testid="assistant-answer"]')); await sleep(2500);
      const src = page.locator('[data-testid="assistant-answer"]').getByText(/^Sources:/).first();
      await pScroll(src, 700, 900); await moveTo(src);
      fact("answer", await text(page.locator('[data-testid="assistant-answer"]')));
    },
    safety: async () => {
      await pScroll(panel.getByText("What do you want to do?"), 110, 1000);
      await moveTo(panel.getByText("reads only", { exact: true })); await sleep(3000);
      await moveTo(panel.getByText("Not stored or logged.", { exact: false })); await sleep(2000);
      await page.keyboard.press("Escape"); await settle();
      if (await panel.count()) { await page.keyboard.press("Alt+Shift+A"); await settle(); }
      await moveTo(page.getByRole("button", { name: /^Assistant/ }).first());
      fact("btn", await text(page.getByRole("button", { name: /^Assistant/ }).first()));
    },
  };
};
