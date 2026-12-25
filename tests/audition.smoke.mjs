// Smoke test for the listening page in headless Chromium.
//
//   npm run smoke                      # assertions only
//   npm run smoke -- path/to/shots     # also save screenshots there

import assert from "node:assert/strict";
import { mkdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import puppeteer from "puppeteer-core";
import { ROOT, chromePath, serve } from "../tools/static-server.mjs";

const SHOTS = process.argv[2] ? resolve(process.argv[2]) : null;
if (SHOTS) mkdirSync(SHOTS, { recursive: true });
const { sounds } = JSON.parse(readFileSync(join(ROOT, "data/sounds/index.json"), "utf8"));
const { server, origin } = await serve();
const browser = await puppeteer.launch({ executablePath: chromePath(), args: ["--no-sandbox", "--mute-audio"] });
const errors = [];
let failed = 0;
async function check(name, fn) {
  try {
    await fn();
    console.log(`ok   ${name}`);
  } catch (err) {
    failed++;
    console.log(`FAIL ${name}: ${err.message.split("\n")[0]}`);
  }
}

try {
  const page = await browser.newPage();
  await page.setViewport({ width: 1000, height: 900 });
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => { if (m.type() === "error") errors.push(m.text()); });

  await check("lists every sound", async () => {
    await page.goto(`${origin}/web/`);
    await page.waitForSelector("#sounds button");
    assert.equal((await page.$$("#sounds button")).length, sounds.length);
  });

  await check("every sound decodes to its listed length and isn't silent", async () => {
    const got = await page.evaluate(async (list) => {
      const ctx = new OfflineAudioContext(1, 48000, 48000);
      return Promise.all(list.map(async (s) => {
        const b = await ctx.decodeAudioData(await (await fetch(`/data/sounds/${s.file}`)).arrayBuffer());
        return { seconds: b.duration, peak: b.getChannelData(0).reduce((m, x) => Math.max(m, Math.abs(x)), 0) };
      }));
    }, sounds);
    got.forEach((g, i) => {
      assert.ok(Math.abs(g.seconds - sounds[i].duration) < 0.1, `${sounds[i].id}: ${g.seconds} s`);
      assert.ok(g.peak > 0.1 && g.peak <= 1, `${sounds[i].id}: peak ${g.peak}`);
    });
  });

  await check("settings and sound come from the address, and go back into it", async () => {
    const id = sounds.at(-1).id;
    await page.goto("about:blank");
    await page.goto(`${origin}/web/?cutoff=400&noise=0.4&rev=1&rate=junk#${id}`);
    await page.waitForSelector("#play:not([disabled])");
    const value = (name) => page.$eval(`[name=${name}]`, (e) => e.value);
    assert.deepEqual([await value("cutoff"), await value("noise"), await value("rev"), await value("rate")], ["400", "0.4", "1", "1"]);
    assert.equal(await page.$eval("#link", (a) => a.textContent), `/web/?cutoff=400&noise=0.4&rev=1#${id}`);
  });

  await check("plays, in hard mode and plain, and stops", async () => {
    const loud = () => page.waitForFunction(() => {
      const c = document.querySelector("#wave");
      const d = c.getContext("2d").getImageData(0, 0, c.width, Math.floor(c.height * 0.4)).data;
      return d.some((v, i) => i % 4 === 3 && v > 0);
    }, { timeout: 5000, polling: "raf" });
    await page.click("#play");
    await loud();
    if (SHOTS) await page.screenshot({ path: join(SHOTS, "listening.png") });
    await page.click("#plain");
    assert.equal(await page.$eval("#link", (a) => a.textContent), `/web/#${sounds.at(-1).id}`);
    await loud();
    await page.click("#stop");
    assert.equal(await page.$eval("#time", (e) => e.textContent), await page.evaluate(() => new Promise((r) => {
      requestAnimationFrame(() => requestAnimationFrame(() => r(document.querySelector("#time").textContent)));
    })));
  });

  await check("no page errors", async () => assert.deepEqual(errors, []));
} finally {
  await browser.close();
  server.close();
}
process.exit(failed ? 1 : 0);
