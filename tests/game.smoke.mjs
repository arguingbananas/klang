// Smoke test for the game: three phones play a whole (short) game in
// headless Chromium against the real server.
//
//   npm run smoke:game                   # assertions only
//   npm run smoke:game -- path/to/shots  # also save screenshots there
//
// tests/game_launcher.py starts the server with fast timings and 3 rounds:
//   round 1: Ben guesses wrong, Ana right by tapping a suggestion; Cy joins late and must wait
//   round 2: everyone guesses wrong; Ben reloads his page
//   round 3: nobody guesses (time runs out)
// then the final scores and Play again, with Cy playing.

import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { mkdirSync } from "node:fs";
import { join, resolve } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";
import { chromePath } from "../tools/static-server.mjs";

const HERE = fileURLToPath(new URL(".", import.meta.url));
const SHOTS = process.argv[2] ? resolve(process.argv[2]) : null;
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const server = spawn("python3", [join(HERE, "game_launcher.py")], { stdio: ["ignore", "pipe", "inherit"] });
const port = await new Promise((ok, fail) => {
  createInterface({ input: server.stdout }).once("line", ok);
  server.once("exit", (code) => fail(new Error(`server exited (${code})`)));
});
const base = `http://127.0.0.1:${port}/`;
const browser = await puppeteer.launch({ executablePath: chromePath(), args: ["--no-sandbox", "--mute-audio"] });

const errors = [];
const stats = { sounds: 0 };
const results = [];
async function check(name, fn) {
  try {
    await fn();
    results.push(["ok", name]);
  } catch (err) {
    results.push(["FAIL", `${name}: ${err.message.replace(/\s+/g, " ")}`]);
  }
}

/** The server's view, from the test-only route. */
const truth = () => fetch(base + "test/answer").then((r) => r.json());
async function until(cond, what, ms = 30_000) {
  const end = Date.now() + ms;
  for (;;) {
    const t = await truth();
    if (cond(t)) return t;
    if (Date.now() > end) throw new Error(`timed out waiting for ${what} (at ${t.status}, round ${t.round})`);
    await wait(40);
  }
}

/** Runs in each phone: lets a test drop or stall its requests, or lose or delay
 * the answers; takes away what older phones lack (AbortSignal.timeout); and
 * keeps the page's AudioContext and scheduled sounds where a test can see them. */
function trouble() {
  const real = window.fetch;
  window.net = { drop: null, stall: null, lose: null, delay: null };
  delete AbortSignal.timeout;
  window.fetch = async (url, options) => {
    const { drop, stall, lose, delay } = window.net;
    if (drop && url.startsWith(drop)) throw new TypeError("dropped by the test");
    if (stall && url.startsWith(stall)) {
      await new Promise((_, fail) => options.signal.addEventListener("abort", () => fail(options.signal.reason)));
    }
    const res = await real(url, options);
    if (lose && url.startsWith(lose)) throw new TypeError("answer lost by the test");
    if (delay && url.startsWith(delay)) await new Promise((r) => setTimeout(r, 1000));
    return res;
  };
  const Real = window.AudioContext;
  window.AudioContext = class extends Real { constructor(...a) { super(...a); window.audio = this; } };
  window.starts = 0;
  const start = AudioBufferSourceNode.prototype.start;
  AudioBufferSourceNode.prototype.start = function (...a) { window.starts++; return start.apply(this, a); };
}
const net = (page, change) => page.evaluate((c) => { Object.assign(window.net, c); }, change);

/** `before`: something to do between typing the name and tapping Join. */
async function phone(name, before) {
  const context = await browser.createBrowserContext();   // own storage, like a separate phone
  const page = await context.newPage();
  await page.setViewport({ width: 390, height: 844, isMobile: true, hasTouch: true });
  page.on("pageerror", (e) => errors.push(`${name}: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(`${name}: ${m.text()}`);
  });
  page.on("response", (r) => {
    if (!r.url().includes("/audio")) return;
    stats.sounds++;
    if (!r.ok()) errors.push(`${name}: ${r.status()} ${r.url()}`);
  });
  await page.evaluateOnNewDocument(trouble);
  await page.goto(base);
  await page.waitForSelector("#join-name", { visible: true });
  await page.type("#join-name", name);
  if (before) await before(page);
  await page.click("#join-form button");
  await page.waitForSelector("#scores li.me", { visible: true });
  return page;
}

const text = (page, sel) => page.$eval(sel, (e) => e.textContent);
/** [[name, score], ...] as a phone shows them, without the "you"/"leader" tags. */
const scoreboard = (page) => page.$$eval("#scores li", (lis) => lis.map((li) => [
  li.querySelector(".name").firstChild.textContent, Number(li.querySelector(".score").textContent)]));
const visible = (page, sel) => page.$eval(sel, (e) => !e.closest("[hidden]"));
const shot = async (page, name) => SHOTS && page.screenshot({ path: join(SHOTS, `${name}.png`) });
/** True once the phone's waveform isn't a flat line: real sound is playing. */
const hears = (page) => page.waitForFunction(() => {
  const c = document.querySelector("#canvas");
  const d = c.getContext("2d").getImageData(0, 0, c.width, c.height).data;
  const row = Math.floor(c.height * 0.45) * c.width * 4;     // above a flat line; steady sounds aren't tall
  for (let i = 3; i < row; i += 4) if (d[i]) return true;
  return false;
}, { timeout: 5000, polling: "raf" }).then(() => true, () => false);
async function guess(page, words) {
  await page.waitForSelector("#guess:not([disabled])");
  await page.type("#guess", words);
  await page.click("#guess-form button");
}

/** A sound that isn't `category`, nor so like it that it would count. */
const wrongFor = (category) => category === "yawn" ? "sneeze" : "yawn";

/** Guess by typing `answer` until it's among the suggestions, then tapping it there. */
async function tapGuess(page, answer) {
  await page.waitForSelector("#guess:not([disabled])");
  const offered = () => page.$$eval("#suggestions button", (all) => all.map((b) => b.textContent));
  assert.deepEqual(await offered(), [], "suggestions before anything is typed");
  // Only the suggestions in the first two rows can be seen.
  const seen = () => page.$$eval("#suggestions button", (all, a) => all.findIndex((b) => b.textContent === a
    && b.getBoundingClientRect().bottom <= b.parentElement.getBoundingClientRect().bottom), answer);
  for (const letter of answer) {
    await page.type("#guess", letter);
    if (await seen() >= 0) break;
  }
  const at = await seen();
  assert.notEqual(at, -1, `${answer} is never suggested where it can be seen`);
  await shot(page, "2b-suggestions");
  const box = await (await page.$(`#suggestions button:nth-child(${at + 1})`)).boundingBox();
  await page.touchscreen.tap(box.x + box.width / 2, box.y + box.height / 2);
}

if (SHOTS) mkdirSync(SHOTS, { recursive: true });
let ana, ben, cy;
try {
  await check("two phones join; the first leads and starts", async () => {
    ana = await phone("Ana", async (page) => {            // the answer to her first try is lost
      await net(page, { lose: "/join" });
      await page.click("#join-form button");
      await page.waitForFunction(() => /Couldn't reach/.test(document.querySelector("#join-error").textContent));
      await net(page, { lose: null });
      await page.waitForSelector("#join-form button:not([disabled])");
    });
    ben = await phone("Ben", async (page) => {            // a poll from before he joins is answered after
      await net(page, { delay: "/state" });
      await wait(400);
      await page.evaluate(() => { document.querySelector("#join-form").addEventListener("submit", () => { window.net.delay = null; }); });
    });
    await wait(1200);
    assert.equal(await visible(ben, "#join-name"), false, "Ben was thrown back to the join screen");
    await ana.waitForSelector("#start-btn:not([disabled])", { visible: true });
    assert.equal(await visible(ben, "#start-btn"), false, "Ben shouldn't see Start");
    assert.match(await text(ben, "#lobby-note"), /Waiting for Ana/);
    await ben.reload();                                    // the sound is off again: ask before round 1
    await ben.waitForSelector("#lobby-sound-btn", { visible: true });
    await shot(ben, "1b-lobby-sound");
    await ben.click("#lobby-sound-btn");
    await ben.waitForSelector("#lobby-sound-btn", { hidden: true });
    await shot(ana, "1-lobby");
    await ana.click("#start-btn");
    await until((t) => t.status === "countdown", "the countdown");
  });

  await check("round 1: the sound plays, a wrong guess puts Ben out, Ana scores", async () => {
    await until((t) => t.status === "playing", "round 1");
    assert.ok(await hears(ana), "Ana's phone is silent");
    assert.ok(await hears(ben), "Ben's phone is silent");
    assert.equal(await visible(ana, "#sound-btn"), false, "asks for a tap although the sound is on");
    assert.match(await text(ana, "#points-line"), /\d+ pts/);
    const { category } = await truth();
    const wrong = wrongFor(category);
    await guess(ben, wrong);
    await ben.waitForFunction(() => /isn't it/.test(document.querySelector("#guess-status").textContent));
    assert.equal(await ben.$eval("#guess", (e) => e.disabled), true, "Ben can guess again");
    await ana.waitForFunction(() => document.querySelector("#scores li:not(.me)")?.classList.contains("out"));
    await shot(ben, "2-wrong-guess");
    await tapGuess(ana, category);
    await until((t) => t.status === "answer", "the answer");
    await ana.waitForFunction(() => !document.querySelector("#answer").hidden);
    assert.equal((await text(ana, "#answer-category")).toLowerCase(), category);
    assert.match(await text(ana, "#answer-result"), /Ana got it: \+\d+/);
    await ben.waitForFunction((w) => document.querySelector("#answer-guesses").textContent.includes(`${w} ✗`), {}, wrong);
    await shot(ana, "3-answer");
  });

  await check("a late joiner waits for the next game", async () => {
    cy = await phone("Cy");
    await cy.waitForFunction(() => /next game/.test(document.querySelector("#scores li.me").textContent));
    await until((t) => t.status === "playing" && t.round === 2, "round 2");
    await cy.waitForFunction(() => document.querySelector("#guess").disabled);
    assert.match(await text(cy, "#guess-status"), /next game/);
  });

  await check("round 2: everyone guessing wrong ends the round", async () => {
    await net(ben, { lose: "/guess" });               // it arrives, but Ben's phone doesn't hear so
    await guess(ben, "qqq");
    await ben.waitForFunction(() => /did arrive/.test(document.querySelector("#guess-status").textContent));
    assert.equal(await ben.$eval("#guess", (e) => e.disabled), true, "Ben can guess again");
    await net(ben, { lose: null });
    await ana.waitForSelector("#guess:not([disabled])");
    await net(ana, { drop: "/guess" });
    const wrong = wrongFor((await truth()).category);
    await tapGuess(ana, wrong);
    await ana.waitForFunction(() => /Couldn't send/.test(document.querySelector("#guess-status").textContent));
    await net(ana, { drop: null });
    await ana.waitForSelector("#guess:not([disabled])");
    assert.equal(await ana.$eval("#guess", (e) => e.value), wrong, "the tapped guess isn't in the box");
    await ana.click("#guess-form button");            // send it again
    const t = await until((x) => x.status === "answer" && x.round === 2, "round 2's answer");
    assert.equal(t.round, 2);
    await ben.waitForFunction(() => /Everyone guessed wrong/.test(document.querySelector("#answer-result").textContent));
  });

  await check("reloading a phone keeps the player and score", async () => {
    const before = await scoreboard(ana);
    await ben.reload();
    await ben.waitForSelector("#scores li.me", { visible: true });
    assert.match(await text(ben, "#scores li.me"), /Ben/);
    assert.deepEqual(await scoreboard(ben), before, "scores differ after reload");
    await ben.waitForSelector("#sound-btn", { visible: true });   // browsers want a tap again
    await ben.click("#sound-btn");
    await ben.waitForFunction(() => document.querySelector("#sound-btn").hidden);
    await until((t) => t.status === "playing" && t.round === 3, "round 3");
    assert.ok(await hears(ben), "Ben's phone is silent after the reload");
    assert.ok(before.find(([n]) => n === "Ana")[1] > 0, "Ana's round-1 points missing");
  });

  await check("round 3: after a phone call the sound is back in step", async () => {
    const before = await ana.evaluate(async () => {
      await window.audio.suspend();
      return window.starts;
    });
    await wait(700);
    await ana.evaluate(() => window.audio.resume());
    await ana.waitForFunction((n) => window.starts > n, { timeout: 2000 }, before);
    const settled = await ana.evaluate(() => window.starts);
    await wait(700);
    assert.equal(await ana.evaluate(() => window.starts), settled, "the sound keeps starting again");
  });

  await check("round 3: sound that stands still, though the browser says it runs, comes back with a tap", async () => {
    await ben.evaluate(() => {
      window.stuck = window.audio;
      const time = window.audio.currentTime;
      Object.defineProperty(window.audio, "currentTime", { get: () => time });
    });
    await ben.waitForSelector("#sound-btn", { visible: true, timeout: 3000 });
    const decoding = ben.evaluate(async () => {            // a sound being read when that happens is given up, not waited for
      const { SoundPlayer } = await import("/js/player.js");
      const p = new SoundPlayer();
      await p.unlock();
      p.ctx.decodeAudioData = () => new Promise(() => {});
      const failed = p.decode(new ArrayBuffer(8)).catch((err) => err.name);
      p.stalled = true;
      await p.unlock();
      return failed;
    });
    assert.equal(await decoding, "AbortError");
    await ben.click("#sound-btn");
    await ben.waitForSelector("#sound-btn", { hidden: true });
    assert.ok(await ben.evaluate(() => window.audio !== window.stuck && window.stuck.state === "closed"), "not started afresh");
    assert.ok(await hears(ben), "Ben's phone is still silent");
  });

  await check("round 3: nobody guesses, time runs out", async () => {
    await until((t) => t.status === "answer" && t.round === 3, "round 3's answer");
    await ana.waitForFunction(() => /Nobody got it/.test(document.querySelector("#answer-result").textContent));
  });

  await check("final scores, then Play again with the late joiner", async () => {
    await until((t) => t.status === "final", "the final scores");
    await ana.waitForSelector("#again-btn:not([disabled])", { visible: true });
    assert.match(await text(ana, "#final-title"), /Ana wins!/);
    assert.equal(await visible(ben, "#again-btn"), false, "Ben shouldn't see Play again");
    await shot(ana, "4-final");
    await net(cy, { stall: "/state" });
    await cy.waitForSelector("#connection", { visible: true, timeout: 6000 });
    await net(cy, { stall: null });
    await cy.waitForSelector("#connection", { hidden: true, timeout: 6000 });
    await ana.click("#again-btn");
    await until((t) => t.status === "countdown", "a new game");
    await cy.waitForFunction(() => !/next game/.test(document.querySelector("#scores li.me").textContent));
    assert.ok((await scoreboard(cy)).every(([, score]) => score === 0), "scores weren't reset");
  });

  await check("no page errors, and every phone fetched its sounds", async () => {
    assert.deepEqual(errors, []);
    assert.ok(stats.sounds >= 7, `only ${stats.sounds} sounds fetched`);
  });
} finally {
  await browser.close();
  server.kill();
}

for (const [status, msg] of results) console.log(`${status.padEnd(4)} ${msg}`);
const failed = results.filter(([s]) => s === "FAIL").length;
console.log(`\n${results.length - failed}/${results.length} passed`);
process.exit(failed ? 1 : 0);
