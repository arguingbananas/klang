// The listening page: play every built sound and try hard-mode settings.
// Settings and the sound are in the address, e.g.
//   /web/?cutoff=400&noise=0.4&rev=1#dog_bark_01

import { PLAIN, SoundPlayer, clean, drawWave } from "./player.js";

const $ = (id) => document.getElementById(id);
const CONTROLS = [
  // name, label, min, max, step, how to show the value
  ["cutoff", "Muffled, from", 100, 20000, 100, (v) => (v >= 20000 ? "off" : `${v} Hz`)],
  ["noise", "Noise on top", 0, 1, 0.05, (v) => (v ? `${Math.round(v * 100)}%` : "off")],
  ["window", "First part only", 0, 4, 0.05, (v) => (v ? `${v.toFixed(2)} s` : "off")],
  ["reverb", "Echo", 0, 1, 0.05, (v) => (v ? `${Math.round(v * 100)}%` : "off")],
  ["rate", "Speed and pitch", 0.5, 2, 0.05, (v) => `${v.toFixed(2)}×`],
  ["rev", "Backwards", 0, 1, 1, (v) => (v ? "on" : "off")],
  ["secs", "Given back over", 0, 60, 1, (v) => (v ? `${v} s` : "never")],
];
const PLAY_SECONDS = 30;

const player = new SoundPlayer();
const buffers = new Map();
let settings = clean(Object.fromEntries(new URLSearchParams(location.search)));
let sounds = [];
let current = null;
let startedAt = null;

function fail(text) { $("error").textContent = text; }

function buildSettings() {
  $("settings").replaceChildren(...CONTROLS.map(([name, label, min, max, step, show]) => {
    const row = document.createElement("label");
    const input = Object.assign(document.createElement("input"), { type: "range", name, min, max, step });
    const value = document.createElement("output");
    input.value = settings[name];
    value.textContent = show(settings[name]);
    input.addEventListener("input", () => {
      settings = clean({ ...settings, [name]: input.value });
      value.textContent = show(settings[name]);
      updateLink();
    });
    input.addEventListener("change", () => { if (startedAt !== null) play(); });
    row.append(label, input, value);
    return row;
  }));
}

function updateLink() {
  const q = new URLSearchParams();
  for (const key of Object.keys(PLAIN)) if (settings[key] !== PLAIN[key]) q.set(key, settings[key]);
  const url = `${location.pathname}${q.size ? `?${q}` : ""}${current ? `#${current.id}` : ""}`;
  history.replaceState(null, "", url);
  $("link").href = url;
  $("link").textContent = url;
}

function choose(id) {
  const next = sounds.find((s) => s.id === id);
  if (!next) return;
  if (next !== current) stop();
  current = next;
  $("title").textContent = `${current.label} (${current.id})`;
  $("about").textContent = `${current.description}. ${current.duration} s. ${current.credit}`;
  $("play").disabled = false;
  for (const b of $("sounds").querySelectorAll("button")) b.setAttribute("aria-current", String(b.dataset.id === id));
  updateLink();
}

async function play() {
  const wanted = current;
  if (!wanted) return;
  try {
    await player.unlock();
    if (!buffers.has(wanted.id)) {
      const res = await fetch(`../data/sounds/${wanted.file}`);
      if (!res.ok) throw new Error(`${res.status} for ${wanted.file}`);
      buffers.set(wanted.id, await player.decode(await res.arrayBuffer()));
    }
    if (current !== wanted) return;
    player.play(buffers.get(wanted.id), { total: PLAY_SECONDS, settings });
    startedAt = performance.now();
    fail("");
  } catch (e) {
    fail(`Couldn't play it: ${e.message}`);
  }
}

function stop() {
  player.stop();
  startedAt = null;
}

const wave = new Float32Array(1024);
function draw() {
  requestAnimationFrame(draw);
  drawWave($("wave"), player.wave(wave), "#f2c14e");
  const t = startedAt === null ? null : (performance.now() - startedAt) / 1000;
  if (t !== null && t > PLAY_SECONDS) stop();
  $("time").textContent = t === null ? "" : `${t.toFixed(1)} s`;
}

async function start() {
  buildSettings();
  const get = async (path) => {
    const res = await fetch(path);
    if (!res.ok) throw new Error(`${res.status} for ${path}`);
    return res.json();
  };
  const [index, data] = await Promise.all([get("../data/sounds/index.json"), get("../data/categories.json")]);
  sounds = index.sounds.map((s) => ({ ...s, ...{ label: data.categories[s.category].label, domain: data.categories[s.category].domain } }));
  const covered = new Set(sounds.map((s) => s.category)).size;
  $("count").textContent = `${sounds.length} sounds, ${covered} of ${Object.keys(data.categories).length} categories`;
  for (const [domain, name] of Object.entries(data.domains)) {
    const here = sounds.filter((s) => s.domain === domain);
    if (!here.length) continue;
    const head = document.createElement("h3");
    head.textContent = name;
    $("sounds").append(head, ...here.map((s) => {
      const b = Object.assign(document.createElement("button"), { type: "button", textContent: s.id.replaceAll("_", " ") });
      b.dataset.id = s.id;
      b.addEventListener("click", () => { choose(s.id); play(); });
      return b;
    }));
  }
  choose(location.hash.slice(1) || sounds[0]?.id);
  updateLink();
}

$("play").addEventListener("click", play);
$("stop").addEventListener("click", stop);
$("plain").addEventListener("click", () => {
  settings = { ...PLAIN };
  buildSettings();
  updateLink();
  if (startedAt !== null) play();
});
window.addEventListener("hashchange", () => choose(location.hash.slice(1)));
start().catch((e) => fail(`Couldn't load the sounds: ${e.message}`));
requestAnimationFrame(draw);
