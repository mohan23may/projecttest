const { chromium } = require("playwright");
const API = "https://api.cloud.example";
const AUTH = { authorization: "Bearer dev:admin@harbourbank.test" };
const T0 = new Date("2026-12-09T11:30:00Z");
async function setup(opts = {}) {
  const b = await chromium.launch();
  const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, deviceScaleFactor: 1, acceptDownloads: true, ...(opts.video ? { recordVideo: { dir: opts.video, size: { width: 1440, height: 900 } } } : {}) });
  const page = await ctx.newPage();
  const tPage = Date.now();
  page.setDefaultTimeout(10000);
  page.on("pageerror", (e) => console.log("PAGEERR", e.message));
  page.on("console", (m) => { if (m.type() === "error") console.log("CONSOLEERR", m.text()); });
  await page.addInitScript(() => {
    let a = 20261209;
    const r = () => { a |= 0; a = (a + 0x6D2B79F5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
    Math.random = r;
    crypto.getRandomValues = (arr) => { const b = new Uint8Array(arr.buffer, arr.byteOffset, arr.byteLength); for (let i = 0; i < b.length; i++) b[i] = Math.floor(r() * 256); return arr; };
    crypto.randomUUID = () => { const b = new Uint8Array(16); crypto.getRandomValues(b); b[6] = (b[6] & 15) | 64; b[8] = (b[8] & 63) | 128; const h = [...b].map((x) => x.toString(16).padStart(2, "0")).join(""); return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`; };
  });
  await page.clock.setFixedTime(T0);
  await page.goto(`${process.env.CONSOLE_URL ?? "http://127.0.0.1:8790"}/index.html`);
  await page.getByText("admin@harbourbank.test", { exact: true }).waitFor({ timeout: 20000 });
  const api = (method, url, body, who) => page.evaluate(async ([m, u, bd, a, au]) => {
    const r = await fetch(a + u, { method: m, headers: { ...au, "content-type": "application/json" }, body: bd ? JSON.stringify(bd) : undefined });
    const t = await r.text(); try { return JSON.parse(t); } catch { return t; }
  }, [method, url, body, API, who ? { authorization: "Bearer dev:" + who } : AUTH]);
  const settle = async () => {
    await page.waitForTimeout(150);
    await page.waitForFunction(() => !document.querySelector('[aria-busy="true"], .animate-spin, .animate-pulse'), null, { timeout: 15000 }).catch(() => undefined);
    await page.waitForTimeout(150);
  };
  const go = async (h) => { await page.evaluate((x) => { window.location.hash = x; }, h); await settle(); await page.evaluate(() => window.scrollTo(0, 0)); };
  return { b, ctx, page, api, settle, go, tPage };
}
module.exports = { setup, API, AUTH };
