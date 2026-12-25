#!/usr/bin/env python3
"""Build Klang's sounds from pipeline/sounds.toml.

    python3 pipeline/build.py              # build every sound
    python3 pipeline/build.py ID ...       # build only these, keep the rest
    python3 pipeline/build.py --check      # check the manifest and data/sounds/ only

For each sound: check the entry and its license, get the original (kept in
data/raw/, gitignored), check its SHA-256, trim it, set its loudness and
encode it. Then write:

    data/sounds/<id>.m4a     mono AAC, no metadata
    data/sounds/index.json   every built sound, with its license and credit
    CREDITS.md               who made the sounds

Nothing is downloaded or written if any entry breaks a rule. Needs ffmpeg
and ffprobe; otherwise the Python standard library only.
"""
from __future__ import annotations

import sys

if sys.version_info < (3, 11):
    sys.exit("Klang needs Python 3.11 or newer (this is %d.%d)." % sys.version_info[:2])

import hashlib
import json
import re
import shutil
import subprocess
import tomllib
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent

LICENSES = {
    "cc0": "CC0 1.0",
    "cc-by": "CC BY",
    "self": "Recorded for Klang (CC0 1.0)",
}
REFUSED = {
    "sonniss-gdc": "Sonniss doesn't allow its sounds, even edited, to be passed on as separate files, "
                   "and this repository is public",
    "cc-by-nc": "non-commercial licenses aren't allowed",
    "sampling+": "Sampling+ restricts commercial use",
}
SOURCES = {"kaino", "freesound", "lotsofsounds", "itch", "self"}
# CC BY itself, any version or country; not BY-NC, BY-ND or BY-SA.
CC_BY_URL = re.compile(r"https://creativecommons\.org/licenses/by/\d\.\d/([a-z]{2}/)?")
KNOWN_KEYS = {"id", "category", "source", "source_id", "url", "license", "license_url", "attribution",
              "sha256", "trim_start_sec", "trim_end_sec", "notes"}
REQUIRED = ("id", "category", "source", "source_id", "license", "sha256", "notes")
ID = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*")
SOURCE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
RAW_TYPES = (".wav", ".flac", ".aiff", ".mp3", ".ogg", ".m4a")
MAX_RAW_BYTES = 50 * 1024 * 1024
KAINO_MCP = "https://kaino.dev/mcp"
USER_AGENT = "klang-pipeline/0.1"
PEAK_DBTP = -1.5
LOUDNESS_TOLERANCE = 2.0       # LU; more than this off target is reported


class BuildError(Exception):
    pass


# --- the manifest ----------------------------------------------------------

def https(url: object) -> bool:
    return isinstance(url, str) and urlsplit(url).scheme == "https" and bool(urlsplit(url).netloc)


def number(x: object) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def check_manifest(manifest: dict, categories: set[str]) -> list[str]:
    """Everything wrong with sounds.toml, as readable lines. Empty if fine."""
    problems = []
    defaults = manifest.get("defaults", {})
    for key in ("target_lufs", "max_duration_sec", "sample_rate", "bitrate_kbps"):
        if not number(defaults.get(key)):
            problems.append(f"defaults: {key} must be a number")
    seen: set[str] = set()
    for n, s in enumerate(manifest.get("sound", []), 1):
        sid = s.get("id")
        name = sid if isinstance(sid, str) and sid else f"sound {n}"
        def bad(text: str, name=name) -> None:
            problems.append(f"{name}: {text}")
        for key in REQUIRED:
            if not isinstance(s.get(key), str) or not s[key].strip():
                bad(f"{key} is missing")
        for key in sorted(set(s) - KNOWN_KEYS):
            bad(f"unknown key {key!r}")
        if isinstance(sid, str) and not ID.fullmatch(sid):
            bad("id must be lowercase letters, digits and single underscores")
        if sid in seen:
            bad("duplicate id")
        seen.add(sid)
        if s.get("category") not in categories:
            bad(f"unknown category {s.get('category')!r}")
        if s.get("source") not in SOURCES:
            bad(f"unknown source {s.get('source')!r}")
        if not SOURCE_ID.fullmatch(str(s.get("source_id", ""))):
            bad("source_id must be letters, digits, - and _")
        if not re.fullmatch(r"[0-9a-f]{64}", str(s.get("sha256", ""))):
            bad("sha256 of the original must be 64 hex digits")
        lic = s.get("license")
        if lic not in LICENSES:
            bad(f"license {lic!r} isn't allowed" + (f": {REFUSED[lic]}" if lic in REFUSED else ""))
        if lic == "cc-by":
            if not str(s.get("attribution", "")).strip():
                bad("cc-by needs an attribution")
            if not CC_BY_URL.fullmatch(str(s.get("license_url", ""))):
                bad("cc-by needs a license_url like https://creativecommons.org/licenses/by/4.0/")
        if lic == "self" and s.get("source") != "self":
            bad('license "self" is only for our own recordings (source = "self")')
        if lic != "self" and not https(s.get("url")):
            bad("url must be the sound's https:// page")
        start, end = s.get("trim_start_sec", 0.0), s.get("trim_end_sec")
        if not number(start) or start < 0:
            bad("trim_start_sec must be 0 or more")
        elif end is not None and (not number(end) or end <= start):
            bad("trim_end_sec must be after trim_start_sec")
    return problems


# --- originals ---------------------------------------------------------------

def kaino_url(source_id: str) -> str:
    """Ask Kaino's documented endpoint for tools (kaino.dev/llms.txt) for the
    WAV's address, and check it is still CC0."""
    def call(tool: str, args: dict) -> dict:
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                           "params": {"name": tool, "arguments": args}}).encode()
        req = urllib.request.Request(KAINO_MCP, body, {
            "Content-Type": "application/json", "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18", "User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310 (fixed https address)
            text = r.read(1024 * 1024).decode("utf-8")
        if not text.lstrip().startswith("{"):          # a server-sent event
            text = next((ln[5:] for ln in text.splitlines() if ln.startswith("data:")), "{}")
        try:
            return json.loads(text)["result"]["structuredContent"]
        except (ValueError, KeyError, TypeError):
            raise BuildError(f"Kaino gave no answer for {source_id!r}") from None

    item = call("get_library_item", {"collection": "sfx", "id": source_id})
    if item.get("licence") != "CC0-1.0":
        raise BuildError(f"Kaino now lists {source_id!r} as {item.get('licence')!r}, not CC0-1.0")
    url = call("get_library_download", {"collection": "sfx", "id": source_id, "format": "wav"}).get("url")
    if not https(url) or urlsplit(url).hostname != "kaino.dev":
        raise BuildError(f"unexpected download address for {source_id!r}")
    return url


def original(sound: dict, raw: Path) -> Path:
    """The original file: already in data/raw/<source>/, or fetched there."""
    folder = raw / sound["source"]
    for ext in RAW_TYPES:
        path = folder / (sound["source_id"] + ext)
        if path.is_file():
            break
    else:
        if sound["source"] != "kaino":
            raise BuildError(f"no original: download {sound.get('url') or 'your recording'} by hand and save it as "
                             f"data/raw/{sound['source']}/{sound['source_id']}.<{'|'.join(e[1:] for e in RAW_TYPES)}>")
        path = folder / (sound["source_id"] + ".wav")
        folder.mkdir(parents=True, exist_ok=True)
        url = kaino_url(sound["source_id"])            # checked there: https, and Kaino's own
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})  # noqa: S310
        with urllib.request.urlopen(req, timeout=120) as r:  # noqa: S310
            data = r.read(MAX_RAW_BYTES + 1)
        if len(data) > MAX_RAW_BYTES:
            raise BuildError("the original is over 50 MB")
        part = path.with_suffix(".part")
        part.write_bytes(data)
        part.rename(path)
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    if got != sound["sha256"]:
        raise BuildError(f"{path.name} isn't the file sounds.toml names: its sha256 is {got}")
    return path


# --- audio -------------------------------------------------------------------

def run(cmd: list[str]) -> str:
    """Run ffmpeg or ffprobe; return what it printed."""
    p = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL)  # noqa: S603 (no shell)
    if p.returncode:
        raise BuildError(f"{cmd[0]} failed: {p.stderr.strip()[-400:]}")
    return p.stdout + p.stderr


def measure(path: Path, filters: str = "") -> tuple[float, float]:
    """Integrated loudness in LUFS and true peak in dBTP (EBU R 128). Padded
    with a second of silence, so sounds under 0.4 s can be measured too."""
    chain = ",".join(f for f in (filters, "apad=pad_dur=1", "ebur128=peak=true:framelog=quiet") if f)
    out = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-af", chain, "-f", "null", "-"])
    loud = float(re.findall(r"I:\s+(-?[\d.]+) LUFS", out)[-1])
    if loud <= -69:
        raise BuildError("the sound is silent")
    return loud, float(re.findall(r"Peak:\s+(-?[\d.]+) dBFS", out)[-1])


def duration(path: Path) -> float:
    return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                      "-of", "default=nw=1:nk=1", str(path)]).split()[0])


def encode(src: Path, dst: Path, sound: dict, cfg: dict) -> float:
    """Trim, set the loudness, limit the peaks and encode. Returns the
    loudness reached."""
    start = float(sound.get("trim_start_sec", 0.0))
    end = min(sound.get("trim_end_sec", 1e9), duration(src), start + cfg["max_duration_sec"])
    length = end - start
    if length < 0.1:
        raise BuildError("less than 0.1 s of sound after trimming")
    fade = min(0.03, length / 4)
    cut = (f"atrim=start={start:.3f}:end={end:.3f},asetpts=PTS-STARTPTS,aformat=channel_layouts=mono,"
           f"afade=t=in:d=0.003,afade=t=out:st={length - fade:.3f}:d={fade:.3f}")
    gain = cfg["target_lufs"] - measure(src, cut)[0]
    part = dst.with_suffix(".part.m4a")
    ceiling = PEAK_DBTP
    for _ in range(12):
        # 192 kHz while limiting, so peaks between samples are caught too.
        run(["ffmpeg", "-hide_banner", "-nostats", "-y", "-i", str(src), "-vn", "-af",
             f"{cut},volume={gain:.2f}dB,aresample=192000,"
             f"alimiter=limit={10 ** (ceiling / 20):.4f}:level=0:attack=1:release=50,"
             f"aresample={int(cfg['sample_rate'])}",
             "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
             "-c:a", "aac", "-b:a", f"{int(cfg['bitrate_kbps'])}k", "-movflags", "+faststart", str(part)])
        reached, peak = measure(part)
        if peak <= PEAK_DBTP + 0.5:
            break
        ceiling -= min(1.0, peak - PEAK_DBTP)      # encoding raised the peaks: leave more room
    else:
        part.unlink()
        raise BuildError(f"peaks stay at {peak:.1f} dBTP after encoding")
    part.replace(dst)
    return reached


# --- output ------------------------------------------------------------------

def credit(sound: dict) -> str:
    """The line players see with the answer."""
    if sound["license"] == "cc-by":
        return sound["attribution"]
    if sound["license"] == "self":
        return "Recorded for Klang"
    site = {"kaino": "Kaino.dev", "freesound": "Freesound", "lotsofsounds": "Lots of Sounds",
            "itch": "itch.io"}.get(sound["source"], sound["source"])
    return f"{site}, {sound['source_id']} (CC0)"


def index_entry(sound: dict, seconds: float) -> dict:
    return {"id": sound["id"], "category": sound["category"], "file": sound["id"] + ".m4a",
            "duration": round(seconds, 2), "description": sound["notes"], "license": sound["license"],
            "credit": credit(sound), "url": sound.get("url", "")}


def credits_page(sounds: list[dict]) -> str:
    def link(s: dict) -> str:
        return f"[original]({s['url']})" if s.get("url") else "own recording"
    lines = ["# Sound credits", "",
             "Written by `pipeline/build.py` from `pipeline/sounds.toml`; don't edit it by hand.", "",
             "Every sound here was trimmed, set to one loudness and re-encoded. The MIT license covers Klang's code,",
             "not these sounds, which keep the licenses below.", ""]
    by = [s for s in sounds if s["license"] == "cc-by"]
    lines += ["## Attribution required (CC BY)", ""]
    lines += [f"- `{s['id']}`: {s['attribution']} ({link(s)}, [license]({s['license_url']}))" for s in by] or ["None yet."]
    lines += ["", "## Public domain (CC0 1.0)", "", "No credit is required; thanks all the same.", ""]
    lines += [f"- `{s['id']}`: {credit(s)} ({link(s)})" for s in sounds if s["license"] != "cc-by"] or ["None yet."]
    return "\n".join(lines) + "\n"


def check_output(sounds: list[dict], out: Path, credits: Path) -> list[str]:
    """What data/sounds/ and CREDITS.md have that the manifest doesn't say,
    or the other way round."""
    problems = []
    try:
        built = json.loads((out / "index.json").read_text(encoding="utf-8"))["sounds"]
    except (OSError, ValueError, KeyError):
        return ["data/sounds/index.json is missing or damaged"]
    want = [index_entry(s, 0) | {"duration": None} for s in sounds]
    if [b | {"duration": None} for b in built] != want:
        problems.append("data/sounds/index.json doesn't match sounds.toml")
    files = {p.name for p in out.iterdir()} - {"index.json"}
    names = {s["id"] + ".m4a" for s in sounds}
    problems += [f"data/sounds/{n} is missing" for n in sorted(names - files)]
    problems += [f"data/sounds/{n} isn't in sounds.toml: remove it" for n in sorted(files - names)]
    if not credits.is_file() or credits.read_text(encoding="utf-8") != credits_page(sounds):
        problems.append("CREDITS.md doesn't match sounds.toml")
    return problems


def main(argv: list[str], root: Path = ROOT) -> int:
    manifest = tomllib.loads((root / "pipeline" / "sounds.toml").read_text(encoding="utf-8"))
    categories = set(json.loads((root / "data" / "categories.json").read_text(encoding="utf-8"))["categories"])
    sounds = manifest.get("sound", [])
    out, raw = root / "data" / "sounds", root / "data" / "raw"

    def report(problems: list[str], advice: str) -> int:
        for p in problems:
            print(f"error: {p}", file=sys.stderr)
        if problems:
            print(advice, file=sys.stderr)
        return 1 if problems else 0

    if report(check_manifest(manifest, categories), "Nothing was built."):
        return 1
    if argv == ["--check"]:
        code = report(check_output(sounds, out, root / "CREDITS.md"), "Run python3 pipeline/build.py.")
        if not code:
            print(f"ok: {len(sounds)} sounds, every license allowed, index and credits match")
        return code
    unknown = sorted(set(argv) - {s["id"] for s in sounds})
    if unknown:
        return report([f"no sound called {u!r} in sounds.toml" for u in unknown], "Nothing was built.")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            return report([f"{tool} isn't installed (sudo apt install ffmpeg)"], "Nothing was built.")

    out.mkdir(parents=True, exist_ok=True)
    cfg, failed, listing = manifest["defaults"], [], []
    for s in sounds:
        dst = out / (s["id"] + ".m4a")
        if not argv or s["id"] in argv:
            try:
                reached = encode(original(s, raw), dst, s, cfg)
            except (BuildError, OSError) as e:
                failed.append(f"{s['id']}: {e}")
                continue
            off = reached - cfg["target_lufs"]
            note = f"   note: {off:+.1f} LU from the target" if abs(off) > LOUDNESS_TOLERANCE else ""
            print(f"ok   {s['id']:<24} {duration(dst):4.1f} s {dst.stat().st_size // 1024:4d} KB {reached:6.1f} LUFS{note}")
        if dst.is_file():
            listing.append(index_entry(s, duration(dst)))
        else:
            failed.append(f"{s['id']}: not built yet")
    if failed:
        return report(failed, "index.json and CREDITS.md were not updated.")
    (out / "index.json").write_text(json.dumps({"sounds": listing}, indent=1) + "\n", encoding="utf-8")
    (root / "CREDITS.md").write_text(credits_page(sounds), encoding="utf-8")
    return report(check_output(sounds, out, root / "CREDITS.md"), "Fix these before committing.")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
