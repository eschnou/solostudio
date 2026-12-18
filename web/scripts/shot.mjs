#!/usr/bin/env node
// Screenshot the running app with the installed Google Chrome (no browser download).
//
//   node scripts/shot.mjs <out.png> [url-or-hash] [--size 1440x900] [--wait 800] [--full]
//        [--do "<action>; <action>; …"]
//
// Actions run in order before the screenshot (each waits for the UI to settle):
//   click:<selector>        click the first match (CSS, or text=Some label)
//   dblclick:<selector>
//   hover:<selector>
//   fill:<selector>=<text>  type into an input / textarea
//   press:<key>             e.g. press:Space, press:Meta+z, press:Escape
//   wait:<ms>
//   waitfor:<selector>      wait until the element exists (15 s)
//   eval:<js>               run JS in the page
//   shot:<file.png>         take an extra screenshot at this point
//   log:<js>                evaluate JS in the page and print the result (JSON) to stdout
//   drag:<selector>:<dx>,<dy>[:alt]  press on the element's centre (or its right edge with
//                           selector suffix "@right"), move by dx,dy in steps, release
//
// Examples:
//   node scripts/shot.mjs /tmp/home.png
//   node scripts/shot.mjs /tmp/story.png "#/p/my-film-ab12cd/story" --do "click:text=Generate stills; wait:4000"
//
// Exit code 1 and the page's console errors are printed when something fails.
import { chromium } from "playwright-core";

const args = process.argv.slice(2);
const flag = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  if (i < 0) return fallback;
  const v = args[i + 1];
  args.splice(i, 2);
  return v;
};
const full = args.includes("--full") && (args.splice(args.indexOf("--full"), 1), true);
const size = flag("size", "1440x900");
const wait = Number(flag("wait", "700"));
const actions = flag("do", "");
const base = process.env.SOLOSTUDIO_WEB ?? "http://127.0.0.1:5173";
const [out, target = "/"] = args;
if (!out) {
  console.error("usage: shot.mjs <out.png> [url-or-hash] [--size WxH] [--wait ms] [--full] [--do actions]");
  process.exit(2);
}
const url = target.startsWith("http") ? target : `${base}/${target.replace(/^\//, "")}`;
const [width, height] = size.split("x").map(Number);

const browser = await chromium.launch({ channel: "chrome", headless: true, args: ["--autoplay-policy=no-user-gesture-required"] });
const page = await browser.newPage({ viewport: { width, height }, deviceScaleFactor: 2 });
const problems = [];
page.on("console", (m) => m.type() === "error" && problems.push(`console: ${m.text()}`));
page.on("pageerror", (e) => problems.push(`pageerror: ${e.message}`));
page.on("requestfailed", (r) => {
  const failure = r.failure()?.errorText ?? "";
  if (!failure.includes("ERR_ABORTED")) problems.push(`request failed: ${r.url()} ${failure}`);
});

let failed = false;
try {
  await page.goto(url, { waitUntil: "domcontentloaded" });
  await page.waitForTimeout(wait);
  for (const raw of actions.split(";").map((s) => s.trim()).filter(Boolean)) {
    const i = raw.indexOf(":");
    const verb = i < 0 ? raw : raw.slice(0, i);
    const rest = i < 0 ? "" : raw.slice(i + 1);
    if (verb === "click") await page.locator(rest).first().click({ timeout: 8000 });
    else if (verb === "dblclick") await page.locator(rest).first().dblclick({ timeout: 8000 });
    else if (verb === "hover") await page.locator(rest).first().hover({ timeout: 8000 });
    else if (verb === "fill") {
      const eq = rest.indexOf("=");
      await page.locator(rest.slice(0, eq)).first().fill(rest.slice(eq + 1), { timeout: 8000 });
    } else if (verb === "press") await page.keyboard.press(rest);
    else if (verb === "wait") await page.waitForTimeout(Number(rest));
    else if (verb === "waitfor") await page.locator(rest).first().waitFor({ timeout: 15000 });
    else if (verb === "eval") await page.evaluate(rest);
    else if (verb === "shot") await page.screenshot({ path: rest, fullPage: full });
    else if (verb === "log") console.log(`log: ${JSON.stringify(await page.evaluate(rest))}`);
    else if (verb === "drag") {
      // Parse from the right: selectors may contain ":" (e.g. :nth-child).
      let body = rest;
      const alt = body.endsWith(":alt");
      if (alt) body = body.slice(0, -4);
      const cut = body.lastIndexOf(":");
      const parts = [body.slice(0, cut), body.slice(cut + 1)];
      let sel = parts[0];
      const right = sel.endsWith("@right");
      if (right) sel = sel.slice(0, -6);
      const [dx, dy] = parts[1].split(",").map(Number);
      const box = await page.locator(sel).first().boundingBox({ timeout: 8000 });
      if (!box) throw new Error(`drag: no box for ${sel}`);
      const x = right ? box.x + box.width - 3 : box.x + box.width / 2;
      const y = box.y + box.height / 2;
      await page.mouse.move(x, y);
      if (alt) await page.keyboard.down("Alt");
      await page.mouse.down();
      for (let i = 1; i <= 10; i++) await page.mouse.move(x + (dx * i) / 10, y + (dy * i) / 10);
      await page.mouse.up();
      if (alt) await page.keyboard.up("Alt");
    }
    else throw new Error(`unknown action: ${raw}`);
    await page.waitForTimeout(250);
  }
  await page.screenshot({ path: out, fullPage: full });
  console.log(`saved ${out} (${width}x${height}@2x) ${page.url()}`);
} catch (err) {
  failed = true;
  console.error(String(err));
  try {
    await page.screenshot({ path: out });
    console.error(`saved state at failure to ${out}`);
  } catch {
    /* ignore */
  }
} finally {
  if (problems.length) console.error(problems.slice(0, 20).join("\n"));
  await browser.close();
}
process.exit(failed ? 1 : 0);
