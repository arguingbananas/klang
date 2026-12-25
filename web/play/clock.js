// Works out the server's clock on this phone, so every phone can start the
// sound together. Each poll says what time it was on the server at some
// moment between asking and hearing back; the quickest polls pin it down best.

const KEEP = 60;          // polls remembered: about 15 seconds
const ROUNDING_MS = 10;

export class ServerClock {
  constructor() { this.samples = []; }

  get known() { return this.samples.length > 0; }

  get best() { return this.samples.reduce((a, b) => (b.trip < a.trip ? b : a)); }

  /** Best estimate of server time minus this phone's time, in ms. */
  get offset() { return this.best.offset; }

  /** The estimate is right to within this many ms. */
  get uncertainty() { return this.known ? this.best.trip / 2 : Infinity; }

  /** A poll sent at `sent` and answered at `received` (this phone's clock). */
  add(sent, received, serverNow) {
    const trip = received - sent;
    const offset = serverNow - (sent + received) / 2;
    // Each estimate is off by at most half its round trip. If two can't both
    // be right, one of the clocks was reset (the server restarted, or the
    // phone slept): start again.
    if (this.samples.some((s) => Math.abs(s.offset - offset) > (s.trip + trip) / 2 + ROUNDING_MS)) this.samples = [];
    this.samples.push({ trip, offset });
    if (this.samples.length > KEEP) this.samples.shift();
  }

  /** Server time at `local` (this phone's clock). */
  at(local) { return this.known ? local + this.offset : 0; }
}
