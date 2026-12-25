// Unit tests for web/play/clock.js: the server's clock as a phone sees it.
import assert from "node:assert/strict";
import { test } from "node:test";
import { ServerClock } from "../web/play/clock.js";

/** A poll sent at `sent`, `out` ms to the server and `back` ms home. */
const poll = (clock, offset, sent, out, back) => clock.add(sent, sent + out + back, sent + out + offset);

test("unknown before the first poll", () => {
  assert.equal(new ServerClock().at(1234), 0);
});

test("a slow answer doesn't make a phone late", () => {
  const c = new ServerClock();
  for (const [i, back] of [200, 180, 6, 250, 190].entries()) poll(c, 5000, i * 250, 4, back);
  assert.ok(Math.abs(c.at(10_000) - 15_000) <= 5, `off by ${c.at(10_000) - 15_000} ms`);
});

test("the estimate is always within its stated uncertainty", () => {
  const c = new ServerClock();
  assert.equal(c.uncertainty, Infinity);
  const check = () => assert.ok(Math.abs(c.offset - 5000) <= c.uncertainty + 1e-6, `${c.offset} +-${c.uncertainty}`);
  poll(c, 5000, 0, 5, 5);
  check();
  for (let i = 1; i <= 70; i++) { poll(c, 5000, i * 400, 5, 350 + (i % 5) * 10); check(); }   // the quick one ages out
  poll(c, 5000, 30_000, 5, 5);
  check();
  assert.equal(c.uncertainty, 5);
});

test("two phones with different delays agree", () => {
  const a = new ServerClock(), b = new ServerClock();
  for (let i = 0; i < 12; i++) {
    poll(a, 5000, i * 250, 3, 3);
    poll(b, -7000, i * 250, 3, i % 4 ? 200 : 9);     // power saving, awake now and then
  }
  assert.ok(Math.abs((a.at(0) - 5000) - (b.at(0) + 7000)) <= 5);
});

test("a server restart starts the estimate again", () => {
  const c = new ServerClock();
  for (let i = 0; i < 20; i++) poll(c, 90_000, i * 250, 3, 3);
  poll(c, 100, 6000, 30, 30);
  assert.equal(c.at(0), 100);
});

test("old polls are forgotten, so slow drift is followed", () => {
  const c = new ServerClock();
  poll(c, 0, 0, 1, 1);
  for (let i = 1; i <= 60; i++) poll(c, 8, i * 250, 5, 5);
  assert.equal(c.at(0), 8);
});
