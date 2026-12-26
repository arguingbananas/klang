// Unit tests for web/play/suggest.js: the sounds offered while typing.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { suggest } from "../web/play/suggest.js";

const LABELS = ["alarm clock", "barking dog", "chainsaw", "church bell", "dog growling", "wind chimes"];

test("an empty box offers nothing", () => {
  assert.deepEqual(suggest(LABELS, ""), []);
  assert.deepEqual(suggest(LABELS, "  "), []);
  assert.deepEqual(suggest(LABELS, "?"), []);
});

test("any word may start with it; names that begin with it come first", () => {
  assert.deepEqual(suggest(LABELS, "ch"), ["chainsaw", "church bell", "wind chimes"]);
  assert.deepEqual(suggest(LABELS, "dog"), ["dog growling", "barking dog"]);
  assert.deepEqual(suggest(LABELS, "ark"), []);              // not the middle of a word
});

test("capitals, spaces and punctuation don't matter", () => {
  assert.deepEqual(suggest(LABELS, " Church B"), ["church bell"]);
  assert.deepEqual(suggest(LABELS, "Dog "), ["dog growling", "barking dog"]);
  assert.deepEqual(suggest(["dial-up modem"], "dial up"), ["dial-up modem"]);
});

test("no more than the limit", () => {
  assert.equal(suggest(LABELS, "c", 2).length, 2);
});

test("every sound in the game can be reached by typing", () => {
  const { categories } = JSON.parse(readFileSync(new URL("../data/categories.json", import.meta.url), "utf8"));
  const labels = Object.values(categories).map((c) => c.label).sort();
  for (const label of labels) assert.equal(suggest(labels, label)[0], label);
});
