module.exports = (X) => {
  const { page, click, moveTo, moveXY, sleep, settle, signIn, need, fact, text, type, scrollTo, mScroll, top } = X;
  const signOut = async () => {
    const plain = page.getByRole("button", { name: "Sign out", exact: true });
    if (await plain.isVisible().catch(() => false)) { await click(plain, 600); return; }
    await click(page.getByRole("button", { name: "Account" })); await click(page.getByRole("menuitem", { name: "Sign out" }), 600);
  };
  const nav = page.getByRole("navigation", { name: "Console" });
  return {
    prep: async () => { await require("./prep.cjs")(X, "/projects"); },
    unalloc: async () => {
      const u = page.locator('[data-testid="projects-unallocated"]').first();
      fact("unalloc", await text(u));
      fact("banner", await page.locator('[data-testid="projects-contract-banner"]').count());
      fact("href", await u.getAttribute("href"));
      await moveTo(page.getByRole("heading", { name: /projects/i }).first()); await sleep(1500);
      await moveTo(u);
    },
    signin: async () => {
      await signOut();
      await moveTo(page.getByText("admin@harbourbank.test", { exact: true })); await sleep(1500);
      await moveTo(page.getByText("dev@harbourbank.test", { exact: true })); await sleep(1200);
      await moveTo(page.getByText("app@harbourbank.test", { exact: true })); await sleep(1200);
      await moveTo(page.getByText(/^Demo: the back end is simulated/));
      fact("signin", await text(page.locator("main").first().or(page.locator("body"))));
    },
    app: async () => {
      await click(page.locator("li", { hasText: "app@harbourbank.test" }).getByRole("button", { name: "Sign in" }), 800);
      fact("app-projects", await text(page.locator("body")));
      await click(page.getByRole("link", { name: /support-assistant/ }), 800);
      await moveTo(nav); fact("app-nav", await text(nav));
    },
    dev: async () => {
      await signOut();
      await click(page.locator("li", { hasText: "dev@harbourbank.test" }).getByRole("button", { name: "Sign in" }), 800);
      await click(page.getByRole("link", { name: /support-assistant/ }), 800);
      await moveTo(nav); fact("dev-nav", await text(nav));
    },
    admin: async () => {
      await signOut();
      await click(page.locator("li", { hasText: "admin@harbourbank.test" }).getByRole("button", { name: "Sign in" }), 800);
      fact("admin-projects", await text(page.locator("body")));
      await moveTo(page.getByText(/GPUs unallocated/));
    },
    ask: async () => {
      await moveTo(page.getByText("Ask the assistant", { exact: true }));
      await sleep(1000);
      await moveTo(page.getByRole("button", { name: "I'm onboarding my risk data into the clusters" }));
    },
    quota: async () => {
      await moveTo(page.getByText(/GPUs unallocated/)); await sleep(1200);
      await page.getByRole("table").last().scrollIntoViewIfNeeded(); await moveTo(page.getByRole("columnheader", { name: /GPU quota/i }));
    },
    newproj: async () => {
      await scrollTo(page.getByText("New project", { exact: true }), 90);
      await type(page.locator("#pname"), "fraud-lab");
      { const q = page.locator("#pquota"); await moveTo(q); await q.click(); await page.keyboard.press("Control+A"); await q.pressSequentially("4", { delay: 35 }); }
      await moveTo(page.getByText("Services · ", { exact: false }));
      for (const n of ["Bare metal", "Confidential AI", "Managed Slurm", "Workspaces"]) await click(page.getByRole("checkbox", { name: n, exact: true }), 150);
      fact("svc", await text(page.locator("fieldset").first()));
    },
    create: async () => {
      await click(page.getByRole("button", { name: "Create", exact: true }), 1200);
      fact("created", await text(page.locator("main")));
      await moveTo(page.getByText("What do you want to do?"));
    },
    journeys: async () => {
      await moveTo(page.getByText(/^Continue · /)); await sleep(1500);
      await moveTo(page.getByRole("link", { name: /I need GPUs/ })); await sleep(1500);
      await click(page.getByRole("link", { name: /Fine-tune on my data/ }).last(), 800);
      fact("journey", await text(page.locator("main")));
      await moveTo(page.getByText(/steps done/).first());
    },
    guide: async () => {
      const g = page.getByRole("button", { name: "Guide", exact: true });
      if ((await g.getAttribute("aria-pressed")) !== "true") await click(g, 600);
      await moveTo(page.getByText(/Next best step/i).first()); await sleep(1500);
      fact("guide", await text(page.getByRole("complementary").first()));
      await moveTo(page.getByText(/^About /i).first());
    },
  };
};
