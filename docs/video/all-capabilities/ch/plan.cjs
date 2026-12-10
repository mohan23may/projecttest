// Planning: how an organisation plans before it signs in. Starts on the sign-in page, walks the public /plan page
// (eight steps and the ready-to-start checklist; no API call, nothing saved) and returns to sign-in.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top } = X;
  const tid = (t) => page.locator(`[data-testid="${t}"]`).first();
  const TITLES = ["Objective and pipeline", "Data and residency", "Identity and access", "Projects, quotas and billing",
    "Capacity", "Security and guardrails", "Measures of success", "Sign in and start"];
  const stepScene = (n) => async () => {
    const s = tid(`plan-step-${n}`);
    await scrollTo(s, 110, 700);
    fact(`step${n}`, await text(s));
    await moveTo(s.getByText(TITLES[n - 1], { exact: true })); await sleep(2200);
    await moveTo(s.getByText("Owner", { exact: true })); await sleep(1800);
    await moveTo(s.getByText("Have ready", { exact: true })); await sleep(1800);
    await moveTo(s.getByText("Where", { exact: true }));
  };
  return {
    prep: async () => {
      await page.evaluate(() => window.localStorage.setItem("console.guide", "closed"));
      await page.getByText("admin@harbourbank.test", { exact: true }).waitFor();
    },
    signin: async () => {
      await sleep(3000);
      await moveTo(page.getByText("Sign in", { exact: true }).first()); await sleep(2500);
      await moveTo(tid("sign-in-plan"));
      fact("link", await text(tid("sign-in-plan")));
    },
    open: async () => {
      await click(tid("sign-in-plan"), 800);
      fact("title", await text(tid("plan-title")));
      fact("url", page.url());
      await moveTo(tid("plan-title")); await sleep(2000);
      await moveTo(page.getByText("Eight decisions to make before the first sign-in."));
    },
    s1: stepScene(1), s2: stepScene(2), s3: stepScene(3), s4: stepScene(4),
    s5: stepScene(5), s6: stepScene(6), s7: stepScene(7), s8: stepScene(8),
    checklist: async () => {
      const c = tid("plan-checklist");
      await scrollTo(c, 300, 800);
      for (let i = 1; i <= 8; i++) await click(tid(`plan-check-${i}`), 250);
      fact("count", await text(tid("plan-checklist-count")));
      await moveTo(tid("plan-checklist-count")); await sleep(1200);
      await moveTo(page.getByText("Nothing on this page is saved."));
    },
    back: async () => {
      await click(tid("plan-sign-in"), 1000);
      await page.getByText("admin@harbourbank.test", { exact: true }).waitFor({ timeout: 10000 });
      fact("back", page.url());
      await top();
      await moveTo(page.getByText("admin@harbourbank.test", { exact: true }));
    },
  };
};
