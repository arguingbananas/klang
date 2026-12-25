"""Tests for pipeline/build.py: the license gate, and a whole build of
sounds made here (no network)."""
import contextlib
import copy
import hashlib
import io
import json
import math
import shutil
import sys
import tempfile
import tomllib
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "pipeline"))

import build  # noqa: E402

GOOD = {
    "defaults": {"target_lufs": -16.0, "max_duration_sec": 2.0, "sample_rate": 48000, "bitrate_kbps": 96},
    "sound": [{"id": "beep_01", "category": "beep", "source": "self", "source_id": "beep", "license": "self",
               "sha256": "0" * 64, "notes": "A beep"}],
}


class TestManifestRules(unittest.TestCase):
    def problems(self, **changes):
        m = copy.deepcopy(GOOD)
        for key, value in changes.items():
            if value is None:
                m["sound"][0].pop(key, None)
            else:
                m["sound"][0][key] = value
        return " / ".join(build.check_manifest(m, {"beep"}))

    def test_good_manifest(self):
        self.assertEqual(self.problems(), "")

    def test_unapproved_licenses_refused(self):
        for lic in ("sonniss-gdc", "cc-by-nc", "sampling+", "CC0", "", "mit"):
            self.assertIn("isn't allowed", self.problems(license=lic, url="https://example.org/1"), lic)

    def test_cc_by_needs_attribution_and_license_url(self):
        by = {"license": "cc-by", "source": "freesound", "url": "https://freesound.org/s/1/"}
        self.assertIn("needs an attribution", self.problems(**by, attribution=" "))
        self.assertIn("needs a license_url", self.problems(**by, attribution="Beep by A"))
        self.assertEqual(self.problems(**by, attribution="Beep by A",
                                       license_url="https://creativecommons.org/licenses/by/4.0/"), "")

    def test_cc_by_must_link_to_cc_by_itself(self):
        by = {"license": "cc-by", "source": "freesound", "url": "https://freesound.org/s/1/", "attribution": "Beep by A"}
        for path in ("by-nc/4.0/", "by-nd/4.0/", "by-sa/4.0/", "by/4.0/../../by-nc/4.0/", "by/", ""):
            self.assertIn("needs a license_url", self.problems(
                **by, license_url="https://creativecommons.org/licenses/" + path), path)
        self.assertIn("needs a license_url", self.problems(**by, license_url="https://example.org/licenses/by/4.0/"))
        self.assertEqual(self.problems(**by, license_url="https://creativecommons.org/licenses/by/3.0/us/"), "")

    def test_someone_elses_sound_is_not_our_recording(self):
        self.assertIn("only for our own", self.problems(source="freesound"))

    def test_ids_cannot_leave_the_folder(self):
        for bad in ("../beep", "a/b", "Beep", "a b", ".beep"):
            self.assertIn("id must be", self.problems(id=bad), bad)
            self.assertIn("source_id must be", self.problems(source_id="../" + bad))

    def test_other_mistakes(self):
        self.assertIn("unknown category", self.problems(category="nope"))
        self.assertIn("unknown source", self.problems(source="youtube"))
        self.assertIn("https", self.problems(license="cc0", source="kaino", url="http://kaino.dev/x"))
        self.assertIn("sha256", self.problems(sha256="abc"))
        self.assertIn("notes is missing", self.problems(notes=None))
        self.assertIn("unknown key 'licence'", self.problems(licence="cc0"))
        self.assertIn("trim_end_sec", self.problems(trim_start_sec=2.0, trim_end_sec=1.0))
        m = copy.deepcopy(GOOD)
        m["sound"] *= 2
        self.assertIn("beep_01: duplicate id", build.check_manifest(m, {"beep"}))


class TestRepositorySounds(unittest.TestCase):
    @unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg (sudo apt install ffmpeg)")
    def test_no_sound_clips(self):
        for path in (ROOT / "data" / "sounds").glob("*.m4a"):
            self.assertLess(build.measure(path)[1], -0.9, path.name)

    def test_manifest_index_files_and_credits_agree(self):
        manifest = tomllib.loads((ROOT / "pipeline" / "sounds.toml").read_text(encoding="utf-8"))
        categories = json.loads((ROOT / "data" / "categories.json").read_text(encoding="utf-8"))["categories"]
        self.assertEqual(build.check_manifest(manifest, set(categories)), [])
        self.assertEqual(build.check_output(manifest["sound"], ROOT / "data" / "sounds", ROOT / "CREDITS.md"), [])


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"),
                     "needs ffmpeg and ffprobe (sudo apt install ffmpeg)")
class TestBuild(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for d in ("pipeline", "data/raw/self"):
            (self.root / d).mkdir(parents=True)
        (self.root / "data" / "categories.json").write_text(json.dumps({"categories": {"beep": {}}}))
        self.raw = self.root / "data" / "raw" / "self" / "beep.wav"
        with wave.open(str(self.raw), "wb") as w:      # 3 s of a quiet 440 Hz tone
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(44100)
            w.writeframes(b"".join(int(1000 * math.sin(2 * math.pi * 440 * n / 44100)).to_bytes(2, "little", signed=True)
                                   for n in range(3 * 44100)))
        self.sha = hashlib.sha256(self.raw.read_bytes()).hexdigest()

    def build(self, *args, sha=None, lic="self"):
        (self.root / "pipeline" / "sounds.toml").write_text(f'''
[defaults]
target_lufs = -16.0
max_duration_sec = 2.0
sample_rate = 48000
bitrate_kbps = 96
[[sound]]
id = "beep_01"
category = "beep"
source = "self"
source_id = "beep"
license = "{lic}"
sha256 = "{sha or self.sha}"
trim_start_sec = 0.5
notes = "A beep"
''')
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = build.main(list(args), self.root)
        return code, out.getvalue() + err.getvalue()

    def test_trimmed_capped_and_at_the_target_loudness(self):
        self.assertEqual(self.build()[0], 0)
        path = self.root / "data" / "sounds" / "beep_01.m4a"
        self.assertAlmostEqual(build.duration(path), 2.0, delta=0.05)
        loud, peak = build.measure(path)
        self.assertAlmostEqual(loud, -16.0, delta=1.0)
        self.assertLess(peak, -0.9)
        index = json.loads((self.root / "data" / "sounds" / "index.json").read_text())
        self.assertEqual([s["id"] for s in index["sounds"]], ["beep_01"])
        self.assertEqual(self.build("--check")[0], 0)

    def test_changed_original_refused(self):
        code, text = self.build(sha="0" * 64)
        self.assertEqual(code, 1)
        self.assertIn("isn't the file", text)
        self.assertFalse((self.root / "data" / "sounds" / "index.json").exists())

    def test_bad_license_builds_nothing(self):
        code, text = self.build(lic="sonniss-gdc")
        self.assertEqual(code, 1)
        self.assertIn("Sonniss", text)
        self.assertFalse((self.root / "data" / "sounds").exists())

    def test_check_finds_strays_and_edits(self):
        self.build()
        (self.root / "data" / "sounds" / "extra.m4a").write_bytes(b"x")
        (self.root / "CREDITS.md").write_text("edited")
        code, text = self.build("--check")
        self.assertEqual(code, 1)
        self.assertIn("extra.m4a isn't in sounds.toml", text)
        self.assertIn("CREDITS.md doesn't match", text)


if __name__ == "__main__":
    unittest.main()
