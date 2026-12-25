// Klang phone page: join, lobby, rounds, answers and scores.
// The server decides everything (docs/game-spec.md); this page shows the
// state it gets from GET /state every 250 ms, fetches each round's sound
// during the countdown, plays it in time with the server's clock, and sends
// joins, starts and guesses.

import { SoundPlayer, drawWave } from "/js/player.js";
import { ServerClock } from "./clock.js";

const POLL_MS = 250;
const POLL_TIMEOUT_MS = 3000;      // then the poll is given up and tried again
const SEND_TIMEOUT_MS = 5000;      // the same for joins and guesses, and for a sound that stops arriving
const SILENT_MS = 2500;            // no answer for this long: "Reconnecting…"
const TOKEN_KEY = "klang-token";
const INPUT_KEY = "klang-input";   // "type" or "wheel": how this phone guesses

const $ = (id) => document.getElementById(id);
const el = {
  roundLabel: $("round-label"),
  screens: { join: $("screen-join"), lobby: $("screen-lobby"), play: $("screen-play"), final: $("screen-final") },
  joinForm: $("join-form"), joinName: $("join-name"), joinError: $("join-error"),
  lobbyNote: $("lobby-note"), startBtn: $("start-btn"),
  canvas: $("canvas"), countdown: $("countdown"),
  answer: $("answer"), answerCategory: $("answer-category"), answerResult: $("answer-result"),
  pointsLine: $("points-line"), soundBtn: $("sound-btn"), guessForm: $("guess-form"), guess: $("guess"), guessStatus: $("guess-status"),
  wheel: $("wheel"), wheelWord: $("wheel-word"), inputMode: $("input-mode"),
  answerGuesses: $("answer-guesses"), answerCredit: $("answer-credit"),
  finalTitle: $("final-title"), againBtn: $("again-btn"), finalNote: $("final-note"),
  scores: $("scores"), connection: $("connection"),
};

// --- storage (may be unavailable, e.g. private browsing)

function loadToken() {
  try { return localStorage.getItem(TOKEN_KEY); } catch { return null; }
}
function saveToken(token) {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch { /* the game still works until the page is reloaded */ }
}

function loadInputMode() {
  try { return localStorage.getItem(INPUT_KEY) === "wheel" ? "wheel" : "type"; } catch { return "type"; }
}
function saveInputMode(mode) {
  try { localStorage.setItem(INPUT_KEY, mode); } catch { /* kept until reload */ }
}

// --- state

let token = loadToken();
let state = null;            // last /state response
let polledAt = 0;            // performance.now() when it arrived
const clock = new ServerClock();
const player = new SoundPlayer();
let sound = null;            // { round, buffer } once this round's sound is here
let loadingRound = null;     // round id being fetched
let loading = null;          // its AbortController
let unplayable = null;       // round id whose sound this browser can't decode
let playingRound = null;     // round id being played
let playedWithin = 0;        // ms: how sure the clock was when it was scheduled
let lastRoundId = null;
let guessSent = false;
let guessLost = false;       // sent, but no answer came: it may have arrived
let failures = 0;

/** Server time now. */
function serverNow() {
  return clock.at(performance.now());
}

/** A signal that aborts after `ms`. (AbortSignal.timeout needs iOS 16.) */
function giveUpAfter(ms) {
  const stop = new AbortController();
  setTimeout(() => stop.abort(), ms);
  return stop.signal;
}

/** Ask the server. Never throws: status 0 means no answer came. */
async function api(path, body) {
  let res;
  try {
    res = await fetch(path, body === undefined ? { cache: "no-store", signal: giveUpAfter(POLL_TIMEOUT_MS) } : {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      cache: "no-store",
      signal: giveUpAfter(SEND_TIMEOUT_MS),
    });
  } catch {
    return { ok: false, status: 0, data: null };
  }
  let data = null;
  try { data = await res.json(); } catch { /* not JSON */ }
  if (res.ok && !data) return { ok: false, status: 0, data: null };   // cut off part-way
  return { ok: res.ok, status: res.status, data };
}

// --- joining

const JOIN_ERRORS = {
  name_taken: "Someone already has that name.",
  full: "The game is full (8 players).",
  bad_name: "Use 1 to 16 letters or numbers.",
};

// Sent with every try to join, so that when an answer gets lost, the next try
// gets the same player instead of "someone already has that name".
let joinKey = null;
function newKey() {
  return [...crypto.getRandomValues(new Uint8Array(16))].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function join(name) {
  // Rejoining sends only the token: if the server doesn't know it, it refuses
  // (no name), and we show the join screen instead of making a new player.
  joinKey ||= newKey();
  const res = await api("/join", name === undefined ? { token } : { name, key: joinKey });
  if (res.ok) {
    joinKey = null;
    token = res.data.token;
    saveToken(token);
    el.joinError.textContent = "";
    return true;
  }
  if (res.status === 0) {   // keep the token: the server may well know it
    el.joinError.textContent = "Couldn't reach the game. Try again.";
    return false;
  }
  if (token) {            // stored token unknown here (server restarted): start over
    token = null;
    saveToken(null);
    return false;
  }
  el.joinError.textContent = JOIN_ERRORS[res.data?.error] || "Couldn't join. Try again.";
  return false;
}

el.joinForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = el.joinName.value.trim();
  if (!name) {
    el.joinError.textContent = JOIN_ERRORS.bad_name;
    return;
  }
  el.joinForm.querySelector("button").disabled = true;
  turnSoundOn();                    // needs this tap; not waited for
  await join(name);
  el.joinForm.querySelector("button").disabled = false;
  poll(true);
});

el.startBtn.addEventListener("click", async () => {
  el.startBtn.disabled = true;
  await api("/start", { token });
  poll(true);
});

el.againBtn.addEventListener("click", async () => {
  el.againBtn.disabled = true;
  await api("/again", { token });
  poll(true);
});

// --- guessing

el.guessForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = inputMode === "wheel" ? wheelChoice() : el.guess.value.trim();
  const round = state?.round;
  if (!text || !round || guessSent) return;
  guessSent = true;
  el.guess.disabled = true;
  setWheelEnabled(false);
  el.guessForm.querySelector("button").disabled = true;
  const res = await api("/guess", { token, roundId: round.id, guess: text });
  if (state?.round?.id !== round.id) return;       // the next round has begun
  if (res.status === 0) {
    guessSent = false;                              // the next poll says if it arrived
    guessLost = true;
    showGuessStatus("Couldn't send that. Try again.", "bad");
  } else if (res.ok && res.data.correct) {
    showGuessStatus("Correct!", "good");
  } else if (res.ok) {
    showGuessStatus(`“${text}” isn't it. You're out for this sound.`, "bad");
  } else {
    showGuessStatus("Too late for that one.", "bad");
  }
  poll(true);
});

// --- the guess wheel: one sound at a time, alphabetical, wrapping around.
// Drag or flick sideways to move through it, or tap its left or right edge;
// arrow keys and a mouse wheel work too. No keyboard pops up.

const WHEEL_STEP_PX = 40;          // drag distance per sound
let inputMode = loadInputMode();
let wheelIndex = 0;
let wheelOffset = 0;               // px the word is dragged off centre
let wheelEnabled = false;
let wheelDrag = null;              // { id, startX, lastX, lastT, v, moved }
let wheelSpin = 0;                 // requestAnimationFrame id of a flick

function choices() { return state?.choices || []; }
function wheelChoice() { const c = choices(); return c.length ? c[wheelIndex] : ""; }

function drawWheel() {
  el.wheelWord.textContent = wheelChoice();
  el.wheelWord.style.transform = `translateX(${wheelOffset}px)`;
  el.wheelWord.style.opacity = String(1 - Math.min(1, Math.abs(wheelOffset) / WHEEL_STEP_PX) * 0.6);
  el.wheel.setAttribute("aria-valuetext", wheelChoice());
  el.wheel.classList.toggle("off", !wheelEnabled);
}

function stepWheel(n) {
  const c = choices();
  if (!c.length) return;
  wheelIndex = ((wheelIndex + n) % c.length + c.length) % c.length;
}

/** Move by `dx` px of drag: a step for every WHEEL_STEP_PX (dragging left moves forward). */
function dragWheel(dx) {
  wheelOffset += dx;
  while (wheelOffset <= -WHEEL_STEP_PX / 2) { stepWheel(1); wheelOffset += WHEEL_STEP_PX; }
  while (wheelOffset >= WHEEL_STEP_PX / 2) { stepWheel(-1); wheelOffset -= WHEEL_STEP_PX; }
  drawWheel();
}

function settleWheel() {
  cancelAnimationFrame(wheelSpin);
  wheelOffset = 0;
  drawWheel();
}

function flickWheel(v) {          // v: px per ms
  let last = performance.now();
  const frame = (now) => {
    const dt = Math.min(50, now - last);
    last = now;
    dragWheel(v * dt);
    v *= Math.pow(0.994, dt);
    if (Math.abs(v) > 0.05 && wheelEnabled) wheelSpin = requestAnimationFrame(frame);
    else settleWheel();
  };
  cancelAnimationFrame(wheelSpin);
  wheelSpin = requestAnimationFrame(frame);
}

function setWheelEnabled(on) {
  wheelEnabled = on;
  if (!on) { wheelDrag = null; settleWheel(); }
  el.wheel.setAttribute("aria-disabled", String(!on));
  drawWheel();
}

el.wheel.addEventListener("pointerdown", (e) => {
  if (!wheelEnabled) return;
  cancelAnimationFrame(wheelSpin);
  el.wheel.setPointerCapture(e.pointerId);
  wheelDrag = { id: e.pointerId, startX: e.clientX, lastX: e.clientX, lastT: performance.now(), v: 0, moved: 0 };
});
el.wheel.addEventListener("pointermove", (e) => {
  const d = wheelDrag;
  if (!d || e.pointerId !== d.id) return;
  const now = performance.now();
  const dx = e.clientX - d.lastX;
  d.v = 0.7 * d.v + 0.3 * (dx / Math.max(1, now - d.lastT));
  d.lastX = e.clientX;
  d.lastT = now;
  d.moved = Math.max(d.moved, Math.abs(e.clientX - d.startX));
  dragWheel(dx);
});
const endDrag = (e) => {
  const d = wheelDrag;
  if (!d || e.pointerId !== d.id) return;
  wheelDrag = null;
  if (d.moved < 6) {                // a tap: left edge goes back, the rest forward
    const r = el.wheel.getBoundingClientRect();
    stepWheel(e.clientX < r.left + r.width / 3 ? -1 : 1);
    settleWheel();
  } else if (Math.abs(d.v) > 0.3 && performance.now() - d.lastT < 80) {
    flickWheel(d.v);
  } else {
    settleWheel();
  }
};
el.wheel.addEventListener("pointerup", endDrag);
el.wheel.addEventListener("pointercancel", endDrag);
el.wheel.addEventListener("keydown", (e) => {
  if (!wheelEnabled) return;
  const step = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[e.key];
  if (step) { e.preventDefault(); stepWheel(step); settleWheel(); }
  else if (e.key === "Enter") { e.preventDefault(); el.guessForm.requestSubmit(); }
});
el.wheel.addEventListener("wheel", (e) => {
  if (!wheelEnabled) return;
  e.preventDefault();
  stepWheel(Math.sign(e.deltaY || e.deltaX));
  settleWheel();
}, { passive: false });

function applyInputMode() {
  const wheel = inputMode === "wheel";
  el.wheel.hidden = !wheel;
  el.guess.hidden = wheel;
  el.inputMode.textContent = wheel ? "Type instead" : "Use the wheel instead";
}
el.inputMode.addEventListener("click", () => {
  inputMode = inputMode === "wheel" ? "type" : "wheel";
  saveInputMode(inputMode);
  applyInputMode();
  if (inputMode === "wheel") el.wheel.focus({ preventScroll: true });
});
applyInputMode();

function showGuessStatus(text, kind) {
  el.guessStatus.textContent = text;
  el.guessStatus.className = "guess-status " + (kind || "");
}

// --- polling

let pollTimer = null;
let pollCount = 0;           // only the newest poll counts
async function poll(now = false) {
  clearTimeout(pollTimer);
  const thisPoll = ++pollCount;
  if (now !== true && document.hidden) {    // don't poll from a hidden tab
    pollTimer = setTimeout(poll, 1000);
    return;
  }
  const asked = token;
  const sent = performance.now();
  const res = await api(`/state?token=${encodeURIComponent(token || "")}`);
  const received = performance.now();
  if (thisPoll !== pollCount) return;       // a newer poll took over
  if (asked !== token) return poll(true);   // joined meanwhile: this answer is for nobody
  try {
    if (!res.ok) throw new Error(String(res.status));
    state = res.data;
    clock.add(sent, received, state.serverNow);
    polledAt = received;
    failures = 0;
    el.connection.hidden = true;
    if (token && !state.you) {        // our token isn't known (server restarted)
      token = null;
      saveToken(null);
    }
    render();
    updateSound();
  } catch {
    failures += 1;
    el.connection.hidden = failures < 3 && performance.now() - polledAt < SILENT_MS;
  }
  pollTimer = setTimeout(poll, POLL_MS);
}

// --- sound

function turnSoundOn() {
  player.unlock().then(() => updateSound()).catch(() => {});
}
el.soundBtn.addEventListener("click", turnSoundOn);
// After a reload or a phone call the sound is off again: any tap brings it back.
document.addEventListener("pointerup", () => { if (state?.you && !player.ready) turnSoundOn(); });

/** Fetch, start and stop the round's sound to match the game. */
function updateSound() {
  const r = state?.round;
  const inRound = Boolean(r && state.you && ["countdown", "playing", "answer"].includes(state.status));
  el.soundBtn.hidden = !inRound || player.ready;
  if (!inRound || (playingRound && playingRound !== r.id)) {
    player.stop();
    playingRound = null;
  }
  if (loadingRound && (!inRound || loadingRound !== r.id)) loading.abort();   // too late: free the line
  if (!inRound || !player.ctx) return;
  if (sound?.round !== r.id) { loadSound(r.id); return; }
  if (!player.ready) return;
  const elapsed = (serverNow() - r.t0) / 1000;
  if (playingRound === r.id) {
    // Out of step with the others? A phone call stops this phone's audio
    // clock, and later polls time the server better. Before the sound starts
    // a correction can't be heard, so every better estimate is used. After
    // that it can: only for a difference the clock is sure of.
    const off = Math.abs(player.elapsed - elapsed);
    const wrong = elapsed < -0.3 ? off > 0.03 && clock.uncertainty <= playedWithin
      : off > 0.15 + clock.uncertainty / 1000;
    if (!wrong && player.missed < 0.15) return;
  }
  playingRound = r.id;
  playedWithin = clock.uncertainty;
  player.play(sound.buffer, {
    elapsed,
    total: (r.deadline - r.t0) / 1000 + 5,       // on through the answer
  });
}

async function loadSound(round) {
  if (loadingRound === round || unplayable === round) return;
  loadingRound = round;
  // Slow is fine, however long it takes; give up only when nothing arrives.
  const stop = loading = new AbortController();
  let timer = 0;
  const alive = () => { clearTimeout(timer); timer = setTimeout(() => stop.abort(), SEND_TIMEOUT_MS); };
  try {
    alive();
    const res = await fetch(`/round/${round}/audio?token=${encodeURIComponent(token)}`,
      { cache: "no-store", signal: stop.signal });
    if (!res.ok) throw new Error(String(res.status));
    const parts = [];
    for (const reader = res.body.getReader(); ;) {
      alive();
      const { done, value } = await reader.read();
      if (done) break;
      parts.push(value);
    }
    const data = await new Blob(parts).arrayBuffer();
    if (data.byteLength !== Number(res.headers.get("Content-Length"))) throw new Error("cut off");
    try {
      const buffer = await player.decode(data);
      if (state?.round?.id === round) sound = { round, buffer };
    } catch {                       // trying again won't help
      unplayable = round;
      if (state?.round?.id === round) showGuessStatus("This browser can't play the sound. Try Chrome, Safari or Firefox.", "bad");
    }
  } catch { /* the next poll tries again */ }
  clearTimeout(timer);
  if (loadingRound === round) loadingRound = null;
  if (sound?.round === round) updateSound();
}

// --- rendering

function show(name) {
  for (const [key, node] of Object.entries(el.screens)) node.hidden = key !== name;
}

function render() {
  const s = state;
  const me = s.you;
  el.scores.hidden = !me;
  renderScores();

  if (!me) {
    el.roundLabel.textContent = "";
    show("join");
    return;
  }
  if (s.status === "lobby") {
    el.roundLabel.textContent = "Lobby";
    show("lobby");
    const present = s.players.filter((p) => !p.away).length;
    const leader = s.players.find((p) => p.leader);
    el.startBtn.hidden = !me.leader;
    el.startBtn.disabled = present < s.minPlayers;
    el.lobbyNote.textContent = me.leader
      ? (present < s.minPlayers ? "Waiting for at least one more player…" : "Start when everyone's in.")
      : `Waiting for ${leader ? leader.name : "the leader"} to start…`;
    return;
  }
  if (s.status === "final") {
    el.roundLabel.textContent = "Game over";
    show("final");
    const playing = s.players.filter((p) => !p.waiting);
    const best = Math.max(...playing.map((p) => p.score));
    const winners = playing.filter((p) => p.score === best).map((p) => p.name);
    el.finalTitle.textContent =
      !playing.length || best === 0 ? "Final scores" :
      winners.length === 1 ? `${winners[0]} wins!` : `Tie: ${winners.join(" and ")}`;
    el.againBtn.hidden = !me.leader;
    const present = s.players.filter((p) => !p.away).length;
    el.againBtn.disabled = present < s.minPlayers;
    const leader = s.players.find((p) => p.leader);
    el.finalNote.textContent = me.leader ? (present < s.minPlayers ? "Waiting for at least one more player…" : "") : `Waiting for ${leader ? leader.name : "the leader"} to start another game…`;
    return;
  }

  // countdown, playing, answer
  show("play");
  const r = s.round;
  el.roundLabel.textContent = `Round ${r.number} of ${s.totalRounds}`;
  if (r.id !== lastRoundId) {           // new round: reset the guess box
    lastRoundId = r.id;
    guessSent = false;
    guessLost = false;
    el.guess.value = "";
    showGuessStatus("");
    wheelIndex = Math.floor(Math.random() * Math.max(1, choices().length));   // no hint in where it starts
    settleWheel();
  }
  if (guessLost && (me.guessed || s.status === "answer")) {
    guessLost = false;
    showGuessStatus(me.guessed && s.status === "playing" ? "Your guess did arrive, but it isn't it. You're out for this sound." : "", "bad");
  }
  const canGuess = s.status === "playing" && !me.guessed && !me.waiting && !guessSent;
  el.guess.disabled = !canGuess;
  el.guessForm.querySelector("button").disabled = !canGuess;
  if (canGuess !== wheelEnabled) setWheelEnabled(canGuess);
  el.guessForm.hidden = s.status === "answer";
  el.inputMode.hidden = s.status === "answer";
  if (me.waiting) showGuessStatus("Game in progress: you'll play from the next game.", "");

  el.countdown.hidden = s.status !== "countdown";
  el.answer.hidden = s.status !== "answer";
  el.answerGuesses.hidden = s.status !== "answer";
  el.answerCredit.hidden = s.status !== "answer";
  if (s.status === "answer") renderAnswer(s.answer);
}

function renderAnswer(a) {
  el.answerCategory.textContent = a.category;
  el.answerResult.textContent =
    a.endReason === "answered" ? `${a.winner} got it: +${a.points}` :
    a.endReason === "all_out" ? "Everyone guessed wrong." : "Nobody got it.";
  el.answerGuesses.replaceChildren(...a.guesses.map((g) => {
    const li = document.createElement("li");
    const who = document.createElement("span");
    who.textContent = g.name;
    const what = document.createElement("span");
    what.textContent = `${g.guess} ${g.correct ? "✓" : "✗"}`;
    what.className = g.correct ? "good" : "bad";
    li.append(who, what);
    return li;
  }));
  el.answerCredit.textContent = `Sound: ${a.credit}`;
}

function renderScores() {
  const s = state;
  const rows = [...s.players].sort((a, b) => b.score - a.score || a.id - b.id);
  el.scores.replaceChildren(...rows.map((p) => {
    const li = document.createElement("li");
    li.classList.toggle("me", s.you?.id === p.id);
    li.classList.toggle("out", p.out && ["playing", "answer"].includes(s.status));
    li.classList.toggle("away", p.away);
    const name = document.createElement("span");
    name.className = "name";
    const who = document.createElement("span");
    who.className = "who";
    who.textContent = p.name;
    name.append(who);
    const tags = [p.leader && "leader", p.waiting && "next game", p.away && "away", s.you?.id === p.id && "you"].filter(Boolean);
    if (tags.length) {
      const tag = document.createElement("span");
      tag.className = "tag";
      tag.textContent = tags.join(" · ");
      name.append(tag);
    }
    const score = document.createElement("span");
    score.className = "score";
    score.textContent = p.score;
    li.append(name, score);
    return li;
  }));
}

// --- drawing (every animation frame)

const wave = new Float32Array(1024);

function draw() {
  requestAnimationFrame(draw);
  if (el.screens.play.hidden) return;
  const s = state;
  const r = s?.round;
  if (!r) return;
  const now = serverNow();
  drawWave(el.canvas, player.wave(wave), "#f2c14e");
  if (s.status === "countdown") {
    el.countdown.textContent = String(Math.max(1, Math.ceil((r.t0 - now) / 1000)));
    el.pointsLine.textContent = "Get ready to listen…";
  } else if (s.status === "playing") {
    const points = Math.max(1, r.startPoints - Math.max(0, Math.floor((now - r.t0) / r.pointIntervalMs)));
    const strong = document.createElement("strong");
    strong.textContent = `${points} pts`;
    el.pointsLine.replaceChildren("Right now: ", strong);
  } else {
    el.pointsLine.textContent = "";
  }
}

// --- keep the screen on during a game, where the browser allows it

let wakeLock = null;
async function keepAwake() {
  try {
    if ("wakeLock" in navigator && !wakeLock && document.visibilityState === "visible") {
      wakeLock = await navigator.wakeLock.request("screen");
      wakeLock.addEventListener("release", () => { wakeLock = null; });
    }
  } catch { /* not allowed here; fine */ }
}
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) { keepAwake(); poll(true); }
});

// --- start

(async () => {
  if (token) await join();        // rejoin with the stored token
  await poll(true);
  keepAwake();
  requestAnimationFrame(draw);
})();
