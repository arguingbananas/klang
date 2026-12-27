// Klang's sound player, shared by the phone page and the listening page.
//
// Plays one sound over and over from a start time, so every phone in the
// room repeats it together. Hard-mode settings can hide the sound at first
// and give it back over `secs` seconds. Plain play uses none of them.

export const LOOP_GAP = 0.8;        // seconds of silence between repeats
export const MIN_PERIOD = 2;        // a very short sound repeats no faster than this
const OPEN_HZ = 20000;
const STALL_MS = 700;               // the audio clock stood still this long: no sound is coming out
const LEAD = 0.02;                  // seconds between scheduling a sound and hearing it

/** Every setting and its plain value (docs/game-spec.md, section 7). */
export const PLAIN = Object.freeze({
  cutoff: OPEN_HZ,   // low-pass filter at the start, Hz (20000 = off)
  noise: 0,          // masking noise at the start, 0 to 1
  window: 0,         // seconds of the sound heard on the first repeat (0 = all)
  reverb: 0,         // echo at the start, 0 to 1
  rate: 1,           // speed and pitch, 0.5 to 2
  rev: 0,            // 1 = backwards
  secs: 20,          // time until nothing is hidden; 0 = settings stay put
});
const LIMITS = { cutoff: [100, OPEN_HZ], noise: [0, 1], window: [0, 10], reverb: [0, 1], rate: [0.5, 2], rev: [0, 1], secs: [0, 60] };

/** Settings with anything missing or out of range put right. */
export function clean(settings = {}) {
  const out = { ...PLAIN };
  for (const [key, [lo, hi]] of Object.entries(LIMITS)) {
    const raw = settings[key];
    const v = raw === null || raw === "" ? NaN : Number(raw);
    if (raw !== undefined && Number.isFinite(v)) out[key] = Math.min(hi, Math.max(lo, v));
  }
  out.rev = out.rev ? 1 : 0;
  return out;
}

/** How much of the sound is given back after t seconds: 0 to 1. */
export function progress(t, secs) {
  return secs > 0 ? Math.min(1, Math.max(0, t / secs)) : 0;
}

/**
 * The repeats still to play, `elapsed` seconds after the start.
 * @returns {{at: number, offset: number, length: number}[]} for each one: when
 *   (seconds from now), where in the sound, and for how many seconds of it.
 */
export function repeats(duration, elapsed, total, settings = PLAIN) {
  const s = clean(settings);
  const played = duration / s.rate;
  const period = Math.max(MIN_PERIOD, played + LOOP_GAP);
  const list = [];
  for (let start = 0; start < total; start += period) {
    const p = progress(start, s.secs);
    const part = s.window > 0 && s.window < duration ? s.window + (duration - s.window) * p : duration;
    const skip = Math.max(0, elapsed - start) * s.rate;     // joined part-way through
    if (skip >= part) continue;
    list.push({ at: Math.max(0, start - elapsed), offset: skip, length: part - skip });
  }
  return list;
}

function reversed(ctx, buffer) {
  const out = ctx.createBuffer(buffer.numberOfChannels, buffer.length, buffer.sampleRate);
  for (let c = 0; c < buffer.numberOfChannels; c++) out.copyToChannel(buffer.getChannelData(c).slice().reverse(), c);
  return out;
}

/** A few seconds of pink noise (Paul Kellet's filter). */
function pinkNoise(ctx) {
  const buffer = ctx.createBuffer(1, ctx.sampleRate * 4, ctx.sampleRate);
  const d = buffer.getChannelData(0);
  let a = 0, b = 0, c = 0;
  for (let i = 0; i < d.length; i++) {
    const w = Math.random() * 2 - 1;
    a = 0.99765 * a + w * 0.099046;
    b = 0.963 * b + w * 0.2965164;
    c = 0.57 * c + w * 1.0526913;
    d[i] = (a + b + c + w * 0.1848) * 0.12;
  }
  return buffer;
}

/** A plain room: two seconds of noise dying away. */
function room(ctx) {
  const buffer = ctx.createBuffer(2, ctx.sampleRate * 2, ctx.sampleRate);
  for (let c = 0; c < 2; c++) {
    const d = buffer.getChannelData(c);
    for (let i = 0; i < d.length; i++) d[i] = (Math.random() * 2 - 1) * (1 - i / d.length) ** 3;
  }
  return buffer;
}

export class SoundPlayer {
  constructor() {
    this.ctx = null;
    this.gone = null;        // aborted when ctx is given up
    this.analyser = null;
    this.playing = null;     // { nodes, out, start, lag }
    this.clock = null;       // { time, moved, seen }: see checkClock()
    this.stalled = false;
  }

  /** Call from a tap: browsers keep sound off until one. */
  async unlock() {
    if (this.stalled) {      // resuming does nothing for one that claims to run: start afresh
      this.stop();
      this.gone.abort();
      this.ctx.close().catch(() => {});
      this.ctx = this.clock = null;
      this.stalled = false;
    }
    if (!this.ctx) {
      // Without this, an iPhone's silent switch also mutes the game.
      if (navigator.audioSession) navigator.audioSession.type = "playback";
      this.ctx = new AudioContext();
      this.gone = new AbortController();
      this.analyser = this.ctx.createAnalyser();
      this.analyser.fftSize = 1024;
      this.analyser.connect(this.ctx.destination);
    }
    if (this.ctx.state !== "running") await this.ctx.resume();
    return this.ready;
  }

  get ready() {
    return this.ctx?.state === "running" && !this.stalled;
  }

  /** Call every frame. An iPhone can say its sound is running while
   * the audio clock stands still and nothing is heard; `ready` is then false. */
  checkClock(now = performance.now()) {
    const time = this.ctx?.currentTime, { clock } = this;
    const paused = !clock || now - clock.seen > STALL_MS;       // the page itself was asleep: start over
    if (this.ctx?.state !== "running" || paused || time !== clock.time) {
      this.clock = { time, moved: now, seen: now };
      if (this.ctx?.state !== "running" || (clock && time !== clock.time)) this.stalled = false;
      return;
    }
    clock.seen = now;
    if (now - clock.moved >= STALL_MS) this.stalled = true;
  }

  /** Seconds since the start of the first repeat, by the audio clock. */
  get elapsed() {
    return this.playing ? this.ctx.currentTime + LEAD - this.playing.start : 0;
  }

  /** Seconds the audio clock has stood still since play(): a phone call or
   * another app took the sound away for that long. */
  get missed() {
    return this.playing ? performance.now() / 1000 - this.ctx.currentTime - this.playing.lag : 0;
  }

  /** Fails with an AbortError if unlock() starts afresh meanwhile: a closed
   * AudioContext may never finish. Worth trying again, unlike other failures.
   * @param {ArrayBuffer} data @returns {Promise<AudioBuffer>} */
  decode(data) {
    const { signal } = this.gone;
    return Promise.race([
      new Promise((_, fail) => signal.addEventListener("abort", () => fail(new DOMException("", "AbortError")), { once: true })),
      this.ctx.decodeAudioData(data),
    ]);
  }

  /**
   * Repeat `buffer`, as if it had started `elapsed` seconds ago (negative:
   * it starts in the future), until `total` seconds after the start.
   */
  play(buffer, { elapsed = 0, total = 30, settings = PLAIN } = {}) {
    this.stop();
    const { ctx } = this;
    const s = clean(settings);
    const now = ctx.currentTime + LEAD;
    const start = now - elapsed;                    // start of the first repeat
    const shown = start + s.secs;                   // everything is given back
    const nodes = [];
    const out = ctx.createGain();
    out.connect(this.analyser);

    /** A setting that starts at `from` and glides to `to` by `shown`. */
    const glide = (param, from, to, exponential = false) => {
      const p = progress(elapsed, s.secs);
      const value = exponential ? from * (to / from) ** p : from + (to - from) * p;
      param.setValueAtTime(value, now);
      if (s.secs <= 0 || p >= 1) return;
      if (elapsed < 0) param.setValueAtTime(value, start);
      if (exponential) param.exponentialRampToValueAtTime(to, shown);
      else param.linearRampToValueAtTime(to, shown);
    };

    let input = out;
    if (s.reverb > 0) {
      const dry = ctx.createGain(), wet = ctx.createGain(), echo = ctx.createConvolver();
      echo.buffer = room(ctx);
      glide(wet.gain, s.reverb, 0);
      glide(dry.gain, 1 - 0.8 * s.reverb, 1);
      input = ctx.createGain();
      input.connect(dry).connect(out);
      input.connect(echo).connect(wet).connect(out);
    }
    if (s.cutoff < OPEN_HZ) {
      const filter = ctx.createBiquadFilter();
      filter.type = "lowpass";
      glide(filter.frequency, s.cutoff, OPEN_HZ, true);
      filter.connect(input);
      input = filter;
    }
    if (s.noise > 0) {
      const noise = ctx.createBufferSource(), level = ctx.createGain();
      noise.buffer = pinkNoise(ctx);
      noise.loop = true;
      glide(level.gain, s.noise, 0);
      noise.connect(level).connect(out);
      noise.start(Math.max(now, start));
      noise.stop(Math.max(now, start) + Math.max(0.1, total - Math.max(0, elapsed)));
      nodes.push(noise);
    }
    const sound = s.rev ? reversed(ctx, buffer) : buffer;
    for (const r of repeats(buffer.duration, elapsed, total, s)) {
      const node = ctx.createBufferSource();
      node.buffer = sound;
      node.playbackRate.value = s.rate;
      node.connect(input);
      node.start(now + r.at, r.offset, r.length);
      nodes.push(node);
    }
    this.playing = { nodes, out, start, lag: performance.now() / 1000 - ctx.currentTime };
  }

  stop() {
    if (!this.playing) return;
    const { nodes, out } = this.playing;
    this.playing = null;
    for (const n of nodes) n.stop();
    out.disconnect();
  }

  /** The waveform playing now, for drawing: -1 to 1. */
  wave(into) {
    if (this.analyser) this.analyser.getFloatTimeDomainData(into);
    else into.fill(0);
    return into;
  }
}

/** Draw a waveform across a canvas. */
export function drawWave(canvas, wave, color) {
  const dpr = window.devicePixelRatio || 1;
  const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  const c = canvas.getContext("2d");
  c.clearRect(0, 0, w, h);
  c.strokeStyle = color;
  c.lineWidth = 2 * dpr;
  c.beginPath();
  for (let i = 0; i < wave.length; i++) {
    const x = (i / (wave.length - 1)) * w, y = h / 2 - Math.max(-1, Math.min(1, wave[i])) * h * 0.45;
    if (i) c.lineTo(x, y); else c.moveTo(x, y);
  }
  c.stroke();
}
