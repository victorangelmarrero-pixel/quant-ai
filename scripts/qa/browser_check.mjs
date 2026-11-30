// Headless-Chrome interaction + screenshot check for the terminal. Not part of the build.
// Usage: mkdir /tmp/qa-pptr && cd /tmp/qa-pptr && npm i puppeteer-core && cp <repo>/scripts/qa/browser_check.mjs drive.mjs
//        (serve a DEMO workspace on :8766, see docs/TERMINAL.md) then: node drive.mjs

import puppeteer from "puppeteer-core";

const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";
const OUT = "/Users/victor/Projects/quant-ai/docs/screenshots";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const log = [];
const ok = (name, cond, extra = "") => { log.push(`${cond ? "PASS" : "FAIL"} ${name} ${extra}`); };

const browser = await puppeteer.launch({ executablePath: CHROME, headless: "new", args: ["--hide-scrollbars"] });
const page = await browser.newPage();
const errors = [];
page.on("pageerror", (e) => errors.push(String(e.stack || e).split("\n").slice(0, 5).join(" / ")));
page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
await page.setViewport({ width: 1440, height: 900 });
await page.goto("http://127.0.0.1:8766/?symbol=SPY#terminal", { waitUntil: "networkidle0" });
await sleep(1500);

const clickText = async (sel, text) => {
  const hs = await page.$$(sel);
  for (const h of hs) {
    const t = await page.evaluate((e) => e.textContent.trim(), h);
    if (t === text || t.startsWith(text)) { await h.click(); return true; }
  }
  return false;
};

// 1. timeframe switch to 1H loads intraday bars and re-renders
ok("click 1H", await clickText(".seg button", "1H"));
await sleep(2500);
const hasCanvas = await page.$("canvas");
ok("chart canvas present", !!hasCanvas);
await page.screenshot({ path: `${OUT}/13-interaction-1h-chart-1440x900.png` });

// 2. indicators: enable RSI + Bollinger
ok("open indicators menu", await clickText("button", "Indicators"));
await sleep(300);
const boxes = await page.$$("label input[type=checkbox]");
for (const b of boxes) {
  const t = await page.evaluate((e) => e.parentElement.textContent.trim(), b);
  if (t === "RSI 14" || t === "Bollinger") await b.click();
}
await sleep(1200);
await page.mouse.move(700, 500);
await page.screenshot({ path: `${OUT}/14-interaction-indicators-1440x900.png` });

// 3. back to 1D, open order ticket flow: buy $5 SPY simulated
await clickText(".seg button", "1D");
await sleep(1500);
await page.mouse.move(10, 10);
const input = (await page.$$("input.input")).find(Boolean);
const amountInputs = await page.$$("aside input, input.input");
let amt = null;
for (const i of amountInputs) {
  const v = await page.evaluate((e) => e.value, i);
  if (v === "10") amt = i;
}
ok("amount field found", !!amt);
if (amt) {
  await page.evaluate((e) => { e.focus(); e.select(); }, amt);
  await amt.type("5");
}
ok("click Buy", await clickText("button", "Buy SPY"));
await sleep(2000);
const body = await page.evaluate(() => document.body.innerText);
ok("buy confirmation or refusal visible", /Filled \(simulated\)|Order refused/.test(body), body.match(/Filled \(simulated\)[^\n]*|Order refused[^\n]*/)?.[0] ?? "");
await page.screenshot({ path: `${OUT}/15-interaction-order-1440x900.png` });

// 4. positions tab shows SPY, then close it
await clickText("button", "Positions");
await sleep(600);
const txt2 = await page.evaluate(() => document.body.innerText);
ok("positions table lists SPY", /SPY/.test(txt2) && /LONG/.test(txt2));
// 5. splitter drag changes the bottom panel height
const sep = await page.$('[role="separator"]');
const box = await sep.boundingBox();
await page.mouse.move(box.x + 10, box.y + 1);
await page.mouse.down();
await page.mouse.move(box.x + 10, box.y - 120, { steps: 6 });
await page.mouse.up();
await sleep(400);
const box2 = await (await page.$('[role="separator"]')).boundingBox();
ok("horizontal splitter moved up", box2.y < box.y - 80, `${Math.round(box.y)} -> ${Math.round(box2.y)}`);
// 6. collapse right panel
await clickText("button", "◂");
await sleep(500);
await page.screenshot({ path: `${OUT}/16-interaction-collapsed-panels-1440x900.png` });
ok("watchlist collapsed", /WATCHLIST · TICKET/.test(await page.evaluate(() => document.body.innerText)));
// 7. mode switching and nav
await clickText("button", "Backtest");
await sleep(500);
ok("backtest mode banner", /BACKTEST — historical/.test(await page.evaluate(() => document.body.innerText)));
await clickText("button", "🔒 Live");
await sleep(500);
const liveTxt = await page.evaluate(() => document.body.innerText);
ok("live mode locked and no order button", /LIVE — DISABLED/.test(liveTxt) && !/Buy SPY \(simulated\)/.test(liveTxt));
// 8. every page loads without console errors at 1920x1080
await page.setViewport({ width: 1920, height: 1080 });
for (const [h, name] of [["terminal", "17-terminal"], ["lab", "18-lab"], ["portfolio", "19-portfolio"], ["risk", "20-risk"], ["system", "21-system"]]) {
  await page.goto(`http://127.0.0.1:8766/?mode=Paper#${h}`, { waitUntil: "networkidle0" });
  await sleep(2500);
  await page.screenshot({ path: `${OUT}/${name}-1920x1080.png` });
}
ok("no browser console/page errors", errors.length === 0, errors.slice(0, 2).join(" || "));
console.log(log.join("\n"));
await browser.close();
