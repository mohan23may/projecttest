// A. Compute and bare metal (after sign-in): platform-lab
const prep = require("./prep.cjs");
module.exports = (X) => {
  const { page, click, moveTo, sleep, settle, fact, text, scrollTo, mScroll, top, go, ids, type } = X;
  const PL = `/p/${ids["platform-lab"]}`;
  const tab = (n) => page.getByRole("tab", { name: n, exact: true }).or(page.getByRole("link", { name: n, exact: true })).first();
  return {
    prep: async () => { await X.clockAt(30); await prep(X, PL + "/bare-metal?tab=servers"); },
    bm: async () => {
      fact("bm", await text(page.locator("main")));
      await moveTo(page.getByRole("table", { name: "Images" })); await sleep(1500);
      await scrollTo(page.getByText("Network overlay", { exact: true }), 300);
      await moveTo(page.getByText("VXLAN VNI")); await top();
    },
    order: async () => {
      await click(page.getByRole("button", { name: "Order servers" }).first(), 500);
      const s = page.getByRole("dialog", { name: "Order bare-metal servers" });
      await type(s.locator("#bmname"), "train-pool");
      await moveTo(s.locator("#bmgpu")); await s.locator("#bmgpu").selectOption("H100"); await sleep(300);
      await moveTo(s.locator("#bmimage")); const opts = await s.locator("#bmimage option").allInnerTexts(); fact("images", opts.join("|"));
      await s.locator("#bmimage").selectOption({ index: 1 }).catch(() => undefined);
      await moveTo(s.locator("#bmterm")); fact("terms", (await s.locator("#bmterm option").allInnerTexts()).join("|"));
      fact("order", await text(s));
      await click(s.getByRole("button", { name: "Order", exact: true }), 1200);
      fact("allocs", await text(page.locator("main")));
    },
    accept: async () => {
      const s = page.getByRole("dialog").first();
      await moveTo(s.getByText("h100-01")); await sleep(800);
      fact("alloc", await text(s));
      await click(s.getByRole("button", { name: "Acceptance report" }), 800);
      await click(s.getByRole("button", { name: "Verify signature" }), 800);
      fact("verify", await text(s));
      await moveTo(s.getByText(/Signature valid/));
    },
    instance: async () => {
      await page.keyboard.press("Escape"); await settle();
      await go(PL + "/clusters?tab=instances");
      await type(page.locator("#iname"), "analysis-gpu");
      await moveTo(page.locator("#isku")); fact("skus", (await page.locator("#isku option").allInnerTexts()).join("|"));
      await page.locator("#isku").selectOption({ label: "vm-h100-half · 0.5 × H100 (fractional)" }); await sleep(800);
      await moveTo(page.getByText(/USD\/GPU-hour/).first());
      await click(page.getByRole("button", { name: "Launch", exact: true }), 1000);
      fact("inst", await text(page.locator("main")));
      await moveTo(page.getByRole("table", { name: "Instances" }));
    },
    k8s: async () => {
      await click(tab("Kubernetes"), 600);
      fact("k8s", await text(page.locator("main")));
      await moveTo(page.getByText("lab-k8s", { exact: true }));
      await click(page.getByRole("button", { name: "New cluster" }).first(), 500);
      const s = page.getByRole("dialog", { name: "New cluster" });
      await type(s.locator("#cname"), "train-k8s");
      await moveTo(s.locator("#cshape")); fact("shapes", (await s.locator("#cshape option").allInnerTexts()).join("|"));
      await moveTo(s.locator("#cregion")); await moveTo(s.locator("#cversion"));
      await click(s.getByRole("button", { name: "Create cluster" }), 1000);
      fact("k8s2", await text(page.locator("main")));
      await moveTo(page.getByText("train-k8s", { exact: true }));
    },
    slurm: async () => {
      await click(tab("Slurm"), 600);
      await type(page.locator("#sname"), "hpc");
      await moveTo(page.locator("#shost")); fact("shost", (await page.locator("#shost option").allInnerTexts()).join("|"));
      await page.locator("#shost").selectOption({ label: "lab-k8s" }).catch(() => undefined);
      await click(page.getByRole("button", { name: "Create", exact: true }), 1000);
      fact("slurm", await text(page.locator("main")));
    },
    sbatch: async () => {
      await scrollTo(page.locator("#jscript"), 200);
      await moveTo(page.locator("#jscript")); await sleep(800);
      await type(page.locator("#jname"), "risk-sim");
      await click(page.getByRole("button", { name: "Submit (sbatch)" }), 1500);
      fact("sbatch", await text(page.locator("main")));
      await moveTo(page.getByText("risk-sim").last());
    },
    templates: async () => {
      await go(PL + "/fine-tune?tab=templates");
      await type(page.locator("#tname"), "ddp-pretrain");
      await click(page.getByRole("button", { name: "Run", exact: true }), 1200);
      fact("templates", await text(page.locator("main")));
      await moveTo(page.getByText("ddp-pretrain").last());
    },
    queues: async () => {
      await go(PL + "/workloads?tab=queues");
      fact("queues", await text(page.locator("main")));
      await click(page.getByRole("button", { name: "Show Kueue manifests" }), 800);
      await moveTo(page.getByText(/ClusterQueue/).first());
    },
    workspace: async () => {
      await go(PL + "/workloads?tab=workspaces");
      await type(page.locator("#wname"), "analyst-notebook");
      await page.locator("#wprof").selectOption({ index: 1 }); await moveTo(page.locator("#wprof"));
      await click(page.getByRole("button", { name: "Start workspace" }), 1200);
      fact("ws", await text(page.locator("main")));
      await moveTo(page.getByRole("table").last());
    },
    confidential: async () => {
      await go(PL + "/settings?tab=confidential");
      fact("conf", await text(page.locator("main")));
      await moveTo(page.getByText(/not available yet/).first());
    },
  };
};
