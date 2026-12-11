// 4. Set up a project: a new project with its GPU quota, then the metrics: utilisation and idle cost, one resource's
// memory, power and temperature per GPU, and usage from the metering service.
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, top, go, ids, type } = X;
  const { tid } = require("./lib.cjs")(X);
  const RM = `/p/${ids["risk-models"]}`;
  return {
    prep: async () => { await require("./prep.cjs")(X, "/projects"); },
    create: async () => {
      await scrollTo(page.getByText("New project", { exact: true }), 90, 500);
      await type(page.locator("#pname"), "harbour-llm");
      { const q = page.locator("#pquota"); await moveTo(q); await q.click(); await page.keyboard.press("Control+A"); await q.pressSequentially("8", { delay: 40 }); }
      await moveTo(page.getByText(/in your plan/).first()); await sleep(400);
      await click(page.getByRole("button", { name: "Create", exact: true }), 1000);
      fact("created", await text(page.locator("main")).then((t) => t.slice(0, 500)));
      await moveTo(page.getByText("What do you want to do?"));
    },
    settings: async () => {
      await click(page.getByRole("navigation").first().getByText("Settings", { exact: true }), 600);
      fact("settings", await text(page.locator("main")).then((t) => t.slice(0, 500)));
      await moveTo(page.getByText("GPU quota", { exact: true }).first()); await sleep(400);
      await moveTo(page.getByText("Monthly budget", { exact: true }).first());
    },
    util: async () => {
      await go(RM + "/utilisation");
      fact("util", await text(page.locator("main")).then((t) => t.slice(0, 900)));
      for (const k of ["Utilisation", "Busy / held GPU-hours", "Idle cost (USD)"]) { await moveTo(page.getByText(k, { exact: true }).first()); await sleep(500); }
    },
    resource: async () => {
      await scrollTo(page.getByRole("table", { name: "Resources holding GPUs" }), 200, 500);
      await click(page.getByRole("button", { name: "risk-train" }).first(), 800);
      fact("res", await text(page.locator("main")).then((t) => t.slice(0, 600)));
      await moveTo(page.getByText("Memory used", { exact: true }).first()); await sleep(600);
    },
    gpus: async () => {
      const t = page.getByRole("table", { name: "GPUs now" });
      await scrollTo(t, 200, 700);
      fact("gpus", await text(t).then((x) => x.slice(0, 400)));
      await moveTo(t.getByRole("columnheader", { name: "Memory" })); await sleep(500);
      await moveTo(t.getByRole("columnheader", { name: "Power" })); await sleep(500);
      await moveTo(t.getByRole("columnheader", { name: "Temp" }));
    },
    usage: async () => {
      await go(RM + "/usage");
      fact("usage", await text(page.locator("main")).then((t) => t.slice(0, 700)));
      await moveTo(page.getByText(/^Data as of/).first()); await sleep(500);
      for (const k of ["GPU-hours", "Tokens"]) { await moveTo(page.getByText(k, { exact: true }).first()); await sleep(500); }
    },
    outcome: async () => {
      await go("/projects");
      const row = page.getByRole("row", { name: /harbour-llm/ }).first();
      await scrollTo(row, 500, 700);
      fact("project-outcome", await text(row));
      await moveTo(row);
    },
  };
};
