// 2. Roles and responsibilities: sign-in (development sign-in; single sign-on is named on the page), group role
// bindings, and what the organisation admin, a developer and an inference user each see.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids, type } = X;
  const { tid, signOut, signInAs, switchTo } = require("./lib.cjs")(X);
  const SA = `/p/${ids["support-assistant"]}`;
  return {
    prep: async () => { await require("./prep.cjs")(X, "/projects"); },

    signin: async () => {
      await signOut();
      fact("signin", await text(page.locator("body")).then((t) => t.slice(0, 500)));
      await moveTo(page.getByText(/^Development sign-in\./).first()); await sleep(600);
      for (const e of ["admin@harbourbank.test", "dev@harbourbank.test", "app@harbourbank.test"]) { await moveTo(page.getByText(e, { exact: true })); await sleep(500); }
    },

    stepup: async () => {
      await moveTo(page.getByText(/Real sign-in is single sign-on/).first());
    },

    members: async () => {
      await signInAs("admin@harbourbank.test");
      await go(SA + "/settings?tab=project");
      await scrollTo(tid("settings-members"), 160, 500);
      await moveTo(page.locator("#mb-group")); await page.locator("#mb-group").selectOption({ label: "Applications" }); await sleep(300);
      await moveTo(page.locator("#mb-role")); await page.locator("#mb-role").selectOption("viewer"); await sleep(300);
      // Not added: a viewer binding for Applications would widen what the inference user sees later in this chapter.
      await moveTo(tid("settings-members-form").getByRole("button", { name: "Add" })); await sleep(400);
      fact("members", await text(tid("settings-members")));
      await moveTo(tid("settings-members").getByRole("row").last());
    },

    admin: async () => {
      await scrollTo(tid("settings-quota"), 200, 500);
      fact("admin", `${await page.locator('[data-testid="settings-quota"]').count()} quota editor`);
      await moveTo(tid("settings-quota"));
    },

    dev: async () => {
      await top(); await switchTo("dev@harbourbank.test");
      await go(SA + "/settings?tab=project");
      fact("dev", `${await page.locator('[data-testid="settings-quota"]').count()} quota, ${await page.locator('[data-testid="settings-members-form"]').count()} form; ` + await text(page.getByRole("navigation").first()));
      await moveTo(page.getByText(/manage members/).first()); await sleep(600);
      await moveTo(page.getByRole("navigation").first().getByText("Bare metal", { exact: true }));
    },

    app: async () => {
      await top(); await switchTo("app@harbourbank.test");
      await go(SA + "/usage");
      await page.getByRole("navigation").first().getByText("Fine-tune", { exact: true }).waitFor({ state: "detached", timeout: 8000 }).catch(() => undefined);
      fact("app", await text(page.getByRole("navigation").first()));
      await moveTo(page.getByRole("navigation").first()); await sleep(400);
      await moveTo(page.getByRole("navigation").first().getByText("Playground", { exact: true }));
    },
    outcome: async () => {
      await moveTo(page.getByRole("navigation").first().getByText("Deployments", { exact: true })); await sleep(400);
      await moveTo(page.getByRole("navigation").first().getByText("AI gateway", { exact: true }));
    },
  };
};
