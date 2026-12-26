"""Unit tests for server/rules.py (spec sections 2 to 4).

    python3 -m unittest discover -s tests
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import rules  # noqa: E402
from rules import (  # noqa: E402
    GuessChecker, load_categories, normalize, points_at, round_deadline,
    round_end_reason, within_one_edit,
)

CATEGORIES = load_categories(ROOT / "data" / "categories.json")
RAW = json.loads((ROOT / "data" / "categories.json").read_text(encoding="utf-8"))


class TestScoring(unittest.TestCase):
    def test_no_points_before_the_sound(self):
        self.assertEqual(points_at(999, 1000), 0)

    def test_points_fall_by_one_every_interval(self):
        t0 = 10_000
        self.assertEqual([points_at(t0 + ms, t0) for ms in (0, 699, 700, 1400)], [27, 27, 26, 25])

    def test_points_reach_1_at_18_2_s_and_stay(self):
        self.assertEqual(points_at(18_199, 0), 2)
        self.assertEqual(points_at(18_200, 0), 1)
        self.assertEqual(points_at(10 ** 9, 0), 1)

    def test_deadline(self):
        self.assertEqual(round_deadline(0), 23_200)


class TestRoundEnd(unittest.TestCase):
    def test_running(self):
        self.assertIsNone(round_end_reason(5_000, 0, answered=False, players_in=3))

    def test_answered_wins_over_everything(self):
        self.assertEqual(round_end_reason(99_999, 0, answered=True, players_in=0), "answered")

    def test_everyone_out(self):
        self.assertEqual(round_end_reason(5_000, 0, answered=False, players_in=0), "all_out")

    def test_timeout_exactly_at_deadline(self):
        self.assertIsNone(round_end_reason(23_199, 0, answered=False, players_in=2))
        self.assertEqual(round_end_reason(23_200, 0, answered=False, players_in=2), "timeout")


class TestHelpers(unittest.TestCase):
    def test_normalize(self):
        self.assertEqual(normalize("  Ding-DONG!!  "), "ding dong")
        self.assertEqual(normalize("it's a  dog."), "it s a dog")

    def test_within_one_edit(self):
        self.assertTrue(within_one_edit("zipper", "ziper"))     # deletion
        self.assertTrue(within_one_edit("zipper", "zippper"))   # insertion
        self.assertTrue(within_one_edit("zipper", "zippet"))    # change
        self.assertFalse(within_one_edit("zipper", "zpper s"))
        self.assertFalse(within_one_edit("knock", "knocking"))


class TestGuessChecker(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.check = GuessChecker(CATEGORIES)

    def assertMatches(self, guess, *expected):
        self.assertEqual(self.check.matches(guess), set(expected), f"guess {guess!r}")

    def test_labels_synonyms_and_sentences(self):
        self.assertMatches("barking dog", "dog_bark")
        self.assertMatches("a coin dropping on the floor", "coin_drop")
        self.assertMatches("it's someone typing on a keyboard!", "keyboard_typing")
        self.assertMatches("keys jingling", "keys_jingle")

    def test_word_forms(self):
        for guess, category in [("knocks", "door_knock"), ("knocked", "door_knock"), ("snored", "snore"),
                                ("yawns", "yawn"), ("zips", "zipper"), ("hammered", "hammer_nail")]:
            self.assertMatches(guess, category)

    def test_typos(self):
        self.assertMatches("rippng paper", "paper_tear")
        self.assertMatches("keybord", "keyboard_typing")
        self.assertMatches("dgo", )                       # too short to forgive

    def test_words_that_only_look_like_forms(self):
        self.assertMatches("drawer", "drawer_slide")
        self.assertMatches("drawing", "pencil_scribble")
        self.assertMatches("lighter", "lighter_flick")
        self.assertMatches("light", )
        self.assertMatches("toaster", "toaster_pop")
        self.assertMatches("shutting a drawer", "drawer_slide")

    def test_longer_phrase_wins(self):
        self.assertMatches("opening a soda can", "can_open")
        self.assertMatches("soda", "pour_fizzy")
        self.assertMatches("tape measure", "tape_measure")

    def test_shared_term_counts_for_each_sound_it_fits(self):
        self.assertMatches("click", "pen_click", "mouse_click", "light_switch", "camera_shutter")
        self.assertTrue(self.check.is_correct("toast", "toaster_pop"))
        self.assertTrue(self.check.is_correct("toast", "glass_clink"))
        self.assertFalse(self.check.is_correct("toast", "dog_bark"))

    def test_second_term_narrows_a_shared_one(self):
        self.assertMatches("clicking a mouse", "mouse_click")
        self.assertMatches("bell on a bicycle", "bike_bell")

    def test_naming_two_answers_is_wrong(self):
        self.assertMatches("dog or cat", )
        self.assertFalse(self.check.is_correct("dog or cat", "dog_bark"))
        self.assertFalse(self.check.is_correct("click, dog", "mouse_click"))

    def test_extra_words_dont_spoil_a_right_guess(self):
        for guess, category in [
                ("keyboard clicking", "keyboard_typing"), ("clicking on a keyboard", "keyboard_typing"),
                ("keybord clicking", "keyboard_typing"), ("computer keys", "keyboard_typing"),
                ("typing on keys", "keyboard_typing"), ("jingling keys", "keys_jingle"),
                ("cork popping", "bottle_pop"), ("champagne cork popping", "bottle_pop"),
                ("toaster popping", "toaster_pop"), ("popper", "snap_button"),
                ("camera flash", "camera_shutter"), ("toilet flash", "toilet_flush"), ("flashing toilet", "toilet_flush"),
                ("flash of lightning", "thunder"),
                ("whisking eggs in a bowl", "whisk_bowl"), ("cereal bowl", "cereal_pour"),
                ("bowling", "bowling_strike"), ("bowling ball", "bowling_strike")]:
            self.assertMatches(guess, category)
        self.assertMatches("bowl", )
        self.assertMatches("pop", )

    def test_a_typo_never_rules_out_an_exact_word(self):
        self.assertMatches("copper coin", *self.check.matches("coin"))
        self.assertMatches("dog or kiten", *self.check.matches("dog"))     # naming two still gains nothing:
        self.assertMatches("kiten", "cat_purr", "cat_meow")    # the cat wouldn't have counted
        self.assertMatches("clicking a mousse", "mouse_click")   # but a typo may narrow
        self.assertFalse(self.check.is_correct("clicking a mousse", "pen_click"))

    def test_sound_alikes_count_one_way_or_both(self):
        self.assertTrue(self.check.is_correct("goose", "duck"))
        self.assertTrue(self.check.is_correct("dog barking", "wolf"))
        self.assertFalse(self.check.is_correct("wolf", "dog_bark"))
        self.assertFalse(self.check.is_correct("goose or cow", "duck"))

    def test_naming_the_sound_and_one_like_it(self):
        self.assertTrue(self.check.is_correct("angry dog barking", "dog_bark"))
        self.assertTrue(self.check.is_correct("typing on an old typewriter", "keyboard_typing"))
        self.assertFalse(self.check.is_correct("angry dog barking", "duck"))
        self.assertFalse(self.check.is_correct("duck, goose or cow", "duck"))

    def test_a_guess_is_read_one_way_only(self):
        self.assertTrue(self.check.is_correct("chiken door", "chicken"))
        self.assertFalse(self.check.is_correct("chiken door", "door_slam"))
        self.assertFalse(self.check.is_correct("pooring coffee", "blender"))
        self.assertMatches("beeping in my car", "car_horn")
        self.assertFalse(self.check.is_correct("beeping in my car", "smoke_alarm"))

    def test_a_whole_name_outlasts_side_words(self):
        self.assertTrue(self.check.is_correct("train brakes", "train_horn"))
        self.assertFalse(self.check.is_correct("train brakes", "tire_screech"))
        self.assertTrue(self.check.is_correct("rain on the beach", "rain_window"))
        self.assertTrue(self.check.is_correct("walking on a trail", "footsteps_gravel"))    # not a train
        self.assertTrue(self.check.is_correct("sink drain", "faucet"))

    def test_endings_that_hide_an_e(self):
        self.assertMatches("taping", *self.check.matches("tape"))
        self.assertIn("peel_tape", self.check.matches("taping"))
        self.assertMatches("taps", "faucet")

    def test_background_words_never_rule_anything_out(self):
        self.assertMatches("coffee", "blender")
        self.assertMatches("pouring coffee", *self.check.matches("pouring"))
        self.assertMatches("zipping a bag", "zipper")
        self.assertMatches("bag", "plastic_bag")
        self.assertMatches("clicking a mouse in the snow", "mouse_click")
        self.assertFalse(self.check.is_correct("pouring coffee", "blender"))      # nor add an answer

    def test_everyday_guesses(self):
        text = (ROOT / "tests" / "everyday_guesses.txt").read_text(encoding="utf-8")
        lines = "\n".join(ln for ln in text.splitlines() if not ln.startswith("#")).replace("\n    ", " ").splitlines()
        self.assertGreater(len(lines), 80)
        for line in lines:
            category, guesses = line.split(":")
            for guess in guesses.split(";"):
                with self.subTest(guess=guess.strip(), category=category):
                    self.assertTrue(self.check.is_correct(guess, category))

    def test_nothing_named(self):
        for guess in ("", "?!", "the", "water", "seesaw"):
            self.assertMatches(guess, )

    def test_long_guesses_are_cut(self):
        self.assertMatches("x " * 30 + "dog", )


class TestCategoryData(unittest.TestCase):
    """Rules for data/categories.json (spec section 4)."""

    def setUp(self):
        self.check = GuessChecker(CATEGORIES)
        self.owners: dict[tuple, set[str]] = {}
        for category, c in CATEGORIES.items():
            for term in c.terms:
                self.owners.setdefault(self.key(term), set()).add(category)

    def key(self, term):
        return self.check.base_words(normalize(term).split())

    def test_only_listed_terms_are_shared(self):
        shared = {self.key(t) for t in RAW["shared"]}
        self.assertEqual({k for k, cats in self.owners.items() if len(cats) > 1}, shared)

    def test_every_term_alone_means_only_its_own_categories(self):
        for c in CATEGORIES.values():
            for term in c.terms:
                with self.subTest(term=term):
                    self.assertEqual(self.check.matches(term), self.owners[self.key(term)])
                    self.assertLessEqual(len(term), rules.MAX_GUESS_CHARS)

    def test_labels_are_unique_and_not_shared(self):
        # A label is what tapping a suggestion sends, so it must name one sound.
        self.assertEqual(len({c.label for c in CATEGORIES.values()}), len(CATEGORIES))
        for category, c in CATEGORIES.items():
            self.assertEqual(self.check.matches(c.label), {category})

    def test_sound_alikes_exist(self):
        for category, c in CATEGORIES.items():
            self.assertLessEqual(c.also, set(CATEGORIES) - {category}, category)

    def test_background_words_are_terms(self):
        self.assertLessEqual({self.key(t) for t in RAW["loose"]}, set(self.owners))

    def test_tiers_and_domains(self):
        for category, c in CATEGORIES.items():
            self.assertIn(c.tier, ("easy", "medium", "hard"), category)
            self.assertIn(c.domain, RAW["domains"], category)


if __name__ == "__main__":
    unittest.main()
