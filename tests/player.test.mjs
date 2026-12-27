// Unit tests for the parts of web/js/player.js that need no browser.
import assert from "node:assert/strict";
import { test } from "node:test";
import { LOOP_GAP, PLAIN, SoundPlayer, clean, progress, repeats } from "../web/js/player.js";

test("settings are put right", () => {
  assert.deepEqual(clean(), { ...PLAIN });
  assert.deepEqual(clean({ cutoff: "abc", noise: "", rate: null, secs: undefined, junk: 1 }), { ...PLAIN });
  const s = clean({ cutoff: "5", noise: 7, rate: 0, rev: "1", secs: 999 });
  assert.deepEqual([s.cutoff, s.noise, s.rate, s.rev, s.secs], [100, 1, 0.5, 1, 60]);
});

test("progress", () => {
  assert.deepEqual([progress(-1, 20), progress(0, 20), progress(5, 20), progress(99, 20), progress(5, 0)], [0, 0, 0.25, 1, 0]);
});

test("plain play repeats the whole sound with a gap", () => {
  const r = repeats(3, 0, 10);
  assert.deepEqual(r.map((x) => [Number(x.at.toFixed(3)), x.offset, x.length]), [[0, 0, 3], [3 + LOOP_GAP, 0, 3], [2 * (3 + LOOP_GAP), 0, 3]]);
});

test("a short sound doesn't machine-gun", () => {
  assert.deepEqual(repeats(0.3, 0, 5).map((x) => x.at), [0, 2, 4]);
});

test("before the start it waits; joining late picks up in time", () => {
  assert.equal(repeats(3, -1.5, 10)[0].at, 1.5);
  const late = repeats(3, 4.8, 10);                    // 1 s into the second repeat
  assert.equal(late[0].at, 0);
  assert.ok(Math.abs(late[0].offset - 1) < 1e-9 && Math.abs(late[0].length - 2) < 1e-9);
  assert.equal(repeats(3, 3.4, 10)[0].at.toFixed(3), "0.400");   // in the gap: wait
  assert.deepEqual(repeats(3, 60, 10), []);
});

test("first-part-only grows to the whole sound", () => {
  const r = repeats(4, 0, 30, { window: 0.5, secs: 20 });
  const lengths = r.map((x) => x.length);
  assert.equal(lengths[0], 0.5);
  assert.ok(lengths.every((n, i) => i === 0 || n >= lengths[i - 1]));
  assert.equal(lengths.at(-1), 4);
  assert.ok(repeats(4, 0, 30, { window: 0.5, secs: 0 }).every((x) => x.length === 0.5));   // never given back
});

test("speed changes the period, not how much of the sound is played", () => {
  const r = repeats(4, 0, 6, { rate: 2 });
  assert.deepEqual([r[0].length, r[1].at.toFixed(3)], [4, (2 + LOOP_GAP).toFixed(3)]);
});

test("sound that claims to run but stands still isn't ready", () => {
  const player = new SoundPlayer();
  player.checkClock(0);                                  // no sound yet: nothing to check
  assert.equal(player.ready, false);
  player.ctx = { state: "running", currentTime: 0 };
  const at = (ms, time) => { player.ctx.currentTime = time; player.checkClock(ms); return player.ready; };
  assert.ok(at(1000, 1) && at(1300, 1) && at(1600, 1.6) && at(2200, 1.6));      // short hiccups are fine
  assert.equal(at(2400, 1.6), false);
  assert.equal(at(2700, 1.9), true, "it came back by itself");
  assert.equal(at(60_000, 1.9), true, "the page was asleep, not the sound");
  player.ctx.state = "suspended";
  assert.equal(at(60_100, 1.9), false);
  player.ctx.state = "running";
  assert.ok(at(60_400, 1.9) && at(60_700, 1.9), "a pause doesn't count as standing still");
  assert.equal(at(60_900, 1.9), false);
});
