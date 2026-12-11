// node rec.cjs <chapter> [--test]
const fs = require("fs");
const { setup } = require("./common.cjs");
const CH = process.argv[2];
const TEST = process.argv.includes("--test");
const META = JSON.parse(fs.readFileSync("chapters.json", "utf8"));
const scenes = JSON.parse(fs.readFileSync("scenes.json", "utf8")).filter((s) => s[3] === CH);
const durs = fs.existsSync("durations.json") ? JSON.parse(fs.readFileSync("durations.json", "utf8")) : {};
const PAD = 0.8;   // seconds the screen holds after each scene's narration
(async () => {
  const outDir = TEST ? `test/${CH}` : `raw/${CH}`;
  fs.rmSync(outDir, { recursive: true, force: true }); fs.mkdirSync(outDir, { recursive: true });
  const S = await setup(TEST ? {} : { video: outDir });
  const { page, api, settle, go } = S;
  const t0 = S.tPage;
  const sleep = (ms) => page.waitForTimeout(ms);
  const cursor = async () => page.evaluate(() => {
    if (document.getElementById("demo-cursor")) return;
    const c = document.createElement("div"); c.id = "demo-cursor";
    c.style.cssText = "position:fixed;left:1300px;top:850px;width:22px;height:22px;margin:-11px 0 0 -11px;border-radius:50%;background:rgba(79,70,229,.35);border:2px solid rgba(79,70,229,.9);z-index:2147483647;pointer-events:none;transition:left .55s ease,top .55s ease,transform .15s";
    document.body.appendChild(c);
  });
  const moveXY = async (x, y) => { await cursor(); await page.evaluate(([x, y]) => { const c = document.getElementById("demo-cursor"); c.style.left = x + "px"; c.style.top = y + "px"; }, [x, y]); await sleep(600); };
  const moveTo = async (loc, opt = {}) => {
    try { await loc.first().waitFor({ timeout: opt.timeout ?? 8000 }); } catch { console.log("MOVETO missing", String(loc)); return; }
    const l = loc.first(); await l.scrollIntoViewIfNeeded().catch(() => undefined);
    const bb = await l.boundingBox(); if (!bb) return; await moveXY(bb.x + Math.min(bb.width / 2, 120), bb.y + Math.min(bb.height / 2, 40));
  };
  const press = () => page.evaluate(() => { const c = document.getElementById("demo-cursor"); if (c) { c.style.transform = "scale(.7)"; setTimeout(() => c.style.transform = "", 160); } });
  const presses = [];
  const click = async (loc, wait = 400) => {
    const l = loc.first(); await l.waitFor({ timeout: 10000 }); await l.scrollIntoViewIfNeeded().catch(() => undefined);
    await moveTo(l); await press(); presses.push({ t: (Date.now() - t0) / 1000, what: String(loc).slice(0, 90) }); await l.click(); await settle(); await sleep(wait);
  };
  const type = async (loc, text, delay = 35) => { const l = loc.first(); await moveTo(l); await l.click(); await l.fill(""); await l.pressSequentially(text, { delay }); };
  // smooth window scroll so that loc's top lands at y
  const scrollTo = async (loc, y = 120, ms = 800) => {
    const l = loc.first(); try { await l.waitFor({ timeout: 8000 }); } catch { console.log("SCROLL missing", String(loc)); return; }
    const bb = await l.boundingBox(); if (!bb) return;
    const dy = bb.y - y, steps = Math.max(1, Math.round(ms / 30));
    for (let i = 0; i < steps; i++) { await page.evaluate((d) => window.scrollBy(0, d), dy / steps); await sleep(30); }
    await sleep(200);
  };
  const mScroll = async (dy, ms = 800) => { const steps = Math.max(1, Math.round(ms / 30)); for (let i = 0; i < steps; i++) { await page.evaluate((d) => window.scrollBy(0, d), dy / steps); await sleep(30); } await sleep(200); };
  const top = async () => { await page.evaluate(() => window.scrollTo(0, 0)); };
  const facts = {};
  const fact = (k, v) => { facts[k] = v; console.log("FACT", k, "=", typeof v === "string" ? v.replace(/\s+/g, " ").slice(0, 300) : JSON.stringify(v)); };
  const text = async (loc) => (await (loc ?? page.locator("body")).first().innerText()).replace(/\s+/g, " ");
  const need = async (...items) => { const t = await text(page.locator("body")); for (const n of items) if (!(n instanceof RegExp ? n.test(t) : t.includes(n))) { console.log("MISMATCH", CH, String(n)); facts["MISMATCH " + n] = 1; } };
  const kpi = (label) => page.locator("p", { hasText: new RegExp(`^${label}$`) }).first().locator("xpath=following-sibling::p[1]").innerText();
  const meta = META[CH];
  const overlay = async (n, title, card) => page.evaluate(([n, title, card, meta]) => {
    let c = document.getElementById("demo-caption");
    if (!c) { c = document.createElement("div"); c.id = "demo-caption"; document.body.appendChild(c); }
    c.style.cssText = "position:fixed;right:10px;bottom:8px;z-index:2147483646;pointer-events:none;background:rgba(30,27,75,.92);color:#e0e7ff;font:600 11.5px/1.2 system-ui,sans-serif;padding:5px 10px;border-radius:8px;border:1px solid rgba(129,140,248,.5);letter-spacing:.01em;max-width:520px";
    c.textContent = `${n} · ${title}`;
    if (card) {
      const d = document.createElement("div"); d.id = "demo-card";
      d.style.cssText = "position:fixed;inset:0;z-index:2147483645;display:flex;flex-direction:column;align-items:center;justify-content:center;background:linear-gradient(135deg,#0f172a,#312e81);color:white;font-family:system-ui,sans-serif;transition:opacity .6s ease;pointer-events:none";
      d.innerHTML = `<div style="font:600 18px system-ui;letter-spacing:.2em;color:#a5b4fc;text-transform:uppercase">${/^([A-Z]|\d+)$/.test(n) ? "Chapter " + n : n}</div><div style="font:700 52px system-ui;margin-top:14px;text-align:center;max-width:1100px">${title}</div><div style="font:italic 400 24px/1.4 system-ui;margin-top:28px;color:#c7d2fe;max-width:1000px;text-align:center">${meta.sub ?? ""}</div>`;
      document.body.appendChild(d);
    }
  }, [n, title, card, meta]);
  // the scene's caption, a lower third: one short line per scene
  const note = async (t) => page.evaluate((t) => {
    let c = document.getElementById("demo-note");
    if (!c) { c = document.createElement("div"); c.id = "demo-note"; document.body.appendChild(c); }
    c.style.cssText = "position:fixed;left:50%;transform:translateX(-50%);bottom:44px;z-index:2147483646;pointer-events:none;background:rgba(30,27,75,.95);color:#fff;font:600 24px/1.3 system-ui,sans-serif;padding:12px 26px;border-radius:14px;border:1px solid rgba(129,140,248,.7);max-width:1000px;text-align:center;box-shadow:0 10px 30px rgba(0,0,0,.3)";
    c.textContent = t;
  }, t);
  const unnote = async () => page.evaluate(() => document.getElementById("demo-note")?.remove());
  const uncard = async () => { await page.evaluate(() => { const d = document.getElementById("demo-card"); if (d) { d.style.opacity = "0"; setTimeout(() => d.remove(), 700); } }); };
  const projs = await api("GET", "/v1/projects");
  const ids = Object.fromEntries(projs.map((p) => [p.name, p.id]));
  const signIn = async (email) => {
    await page.locator("li", { hasText: email }).getByRole("button", { name: "Sign in" }).click();
    await page.getByRole("heading", { name: /projects/i }).first().waitFor({ timeout: 15000 }); await settle();
  };
  const clockAt = async (min) => { await page.clock.setFixedTime(new Date(Date.parse("2026-12-09T11:30:00Z") + min * 60000)); };
  const X = { note, unnote, clockAt, page, api, settle, go, sleep, moveXY, moveTo, click, type, scrollTo, mScroll, top, fact, text, need, kpi, ids, signIn, durs, uncard, cursor };
  const A = require(`./ch/${CH}.cjs`)(X);
  if (A.prep) await A.prep();
  await cursor();
  await overlay(meta.n, meta.title, true);
  await sleep(300);
  const log = [];
  let first = true;
  for (const [sid, title, line, , act] of scenes) {
    const start = Date.now();
    let err = null;
    if (first) { setTimeout(() => {}, 0); }
    try {
      // a card-only chapter (opening and end cards) keeps its card; others show it for meta.card seconds
      if (first) { first = false; if (!meta.cardOnly) { await sleep((meta.card ?? 1.4) * 1000); await uncard(); await sleep(300); } }
      await overlay(meta.n, meta.title, false);
      if (!meta.cardOnly) await note(title);
      await A[act]();
    } catch (e) { err = String(e.message).split("\n")[0]; console.log("ERR", sid, err); }
    const need = (TEST && process.env.FAST ? 0 : ((durs[sid] ?? 2) + PAD) * 1000) - (Date.now() - start);
    if (need > 0) await sleep(need);
    const end = Date.now();
    log.push({ sid, title, start: (start - t0) / 1000, end: (end - t0) / 1000, over: need < 0 ? -need / 1000 : 0, err });
    console.log(sid, ((end - start) / 1000).toFixed(1), need < 0 ? `OVER ${(-need / 1000).toFixed(1)}` : "", err ? "ERR" : "");
    if (TEST) { await page.screenshot({ path: `${outDir}/${String(log.length).padStart(2, "0")}-${sid}.png` }); }
  }
  await sleep(800);
  fs.writeFileSync(`${outDir}/log.json`, JSON.stringify({ log, presses, facts, end: (Date.now() - t0) / 1000 }, null, 1));
  await S.ctx.close(); await S.b.close();
})();
