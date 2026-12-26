"""Tests for server/game.py: the game with a fake clock (spec sections 2, 5, 6)."""
import json
import random
import sys
import unittest
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "server"))

import rules  # noqa: E402
from game import (  # noqa: E402
    ANSWER_MS, AWAY_MS, COUNTDOWN_MS, MAX_PLAYERS, Game, GameError, clean_name,
    load_clips,
)

CLIPS = load_clips(ROOT / "data")
CATEGORIES = rules.load_categories(ROOT / "data" / "categories.json")
LABELS = sorted(c.label for c in CATEGORIES.values())
INTERVAL = rules.POINT_INTERVAL_MS


class GameTest(unittest.TestCase):
    def setUp(self):
        self.g = Game(CLIPS, CATEGORIES, rng=random.Random(1))
        self.now = 1_000_000

    def join(self, name):
        return self.g.join(self.now, name).token

    def advance(self, ms):
        self.now += ms
        self.g.tick(self.now)

    def started(self, n=3):
        tokens = [self.join(f"P{i}") for i in range(n)]
        self.g.start(self.now, tokens[0])
        self.advance(COUNTDOWN_MS)
        self.assertEqual(self.g.status, "playing")
        return tokens

    def answer(self):
        return CATEGORIES[self.g.round.clip.category].label

    def wrong(self):
        return next(c.label for c in CATEGORIES.values() if c.label != self.answer())

    def guess(self, token, text):
        return self.g.guess(self.now, token, self.g.round.id, text)

    def assertRefused(self, code, fn, *args):
        with self.assertRaises(GameError) as e:
            fn(*args)
        self.assertEqual(e.exception.code, code)


class TestLobby(GameTest):
    def test_first_player_leads_and_needs_two(self):
        a = self.join("Ana")
        self.assertTrue(self.g.state(self.now, a)["you"]["leader"])
        self.assertRefused("too_few_players", self.g.start, self.now, a)
        b = self.join("Ben")
        self.assertRefused("not_leader", self.g.start, self.now, b)
        self.g.start(self.now, a)
        self.assertEqual(self.g.status, "countdown")

    def test_names(self):
        self.assertEqual(clean_name("  Ana   Lee "), "Ana Lee")
        self.assertEqual(clean_name("Ben​\x07"), "Ben")
        for bad in ["", "   ", "x" * 17, None, 5, "\x00\x01"]:
            with self.assertRaises(GameError):
                clean_name(bad)
        self.join("Ana")
        self.assertRefused("name_taken", self.g.join, self.now, "ANA")

    def test_full_at_max_players(self):
        for i in range(MAX_PLAYERS):
            self.join(f"P{i}")
        self.assertRefused("full", self.g.join, self.now, "Late")

    def test_newcomer_takes_longest_away_place_when_full(self):
        tokens = [self.join(f"P{i}") for i in range(MAX_PLAYERS)]
        self.g.touch(self.now + 1, tokens[1])      # P0 and P1 go away; P0 left first
        self.now += AWAY_MS + 2
        for t in tokens[2:]:
            self.g.touch(self.now, t)
        late = self.g.join(self.now, "Late")
        names = [p["name"] for p in self.g.state(self.now, late.token)["players"]]
        self.assertNotIn("P0", names)
        self.assertIn("P1", names)
        self.assertEqual(len(names), MAX_PLAYERS)
        self.assertRefused("bad_token", self.g.start, self.now, tokens[0])
        self.g.join(self.now, "P0")                # the name is free again (P1's place)
        self.assertRefused("full", self.g.join, self.now, "Another")

    def test_replaced_player_still_named_in_answer(self):
        tokens = self.started(2)
        for i in range(2, MAX_PLAYERS):
            self.join(f"W{i}")                     # waiting for the next game
        self.guess(tokens[1], self.wrong())
        self.now += AWAY_MS + 1                    # P1 goes away; the rest check in
        for p in self.g.players:
            if p.token != tokens[1]:
                self.g.touch(self.now, p.token)
        self.g.join(self.now, "Late")
        self.guess(tokens[0], self.answer())
        guesses = self.g.state(self.now, tokens[0])["answer"]["guesses"]
        self.assertEqual([g["name"] for g in guesses], ["P1", "P0"])

    def test_reconnect_with_token_keeps_player(self):
        a = self.join("Ana")
        p = self.g.join(self.now, "anything", a)
        self.assertEqual((p.name, p.token), ("Ana", a))
        self.assertEqual(len(self.g.players), 1)

    def test_bad_token(self):
        self.assertRefused("bad_token", self.g.start, self.now, "nope")
        self.assertRefused("bad_token", self.g.start, self.now, None)

    def test_joining_during_game_waits_for_next(self):
        tokens = self.started(2)
        late = self.g.join(self.now, "Late")
        self.assertTrue(late.waiting)
        self.assertRefused("waiting_for_next_game", self.guess, late.token, self.answer())
        # the late player doesn't count toward "everyone out"
        for t in tokens:
            self.guess(t, self.wrong())
        self.g.tick(self.now)
        self.assertEqual(self.g.round.end_reason, "all_out")


class TestRound(GameTest):
    def test_no_guesses_during_the_countdown(self):
        a = self.join("Ana"); self.join("Ben")
        self.g.start(self.now, a)
        self.assertRefused("round_not_open", self.g.guess, self.now, a, self.g.round.id, "dog")
        self.advance(COUNTDOWN_MS)
        self.assertEqual(self.g.status, "playing")

    def test_correct_guess_scores_by_time(self):
        a, b, _ = self.started()
        self.advance(4 * INTERVAL)
        self.assertTrue(self.guess(b, self.answer()))
        self.assertEqual(self.g.status, "answer")
        self.assertEqual(self.g.round.points, 23)
        self.assertEqual(self.g.by_token[b].score, 23)
        self.assertEqual(self.g.round.end_reason, "answered")

    def test_synonym_counts(self):
        a, *_ = self.started()
        synonym = CATEGORIES[self.g.round.clip.category].synonyms[0]
        self.assertTrue(self.guess(a, f"I think {synonym}!"))

    def test_wrong_guess_puts_you_out(self):
        a, b, c = self.started()
        self.assertFalse(self.guess(a, self.wrong()))
        self.assertRefused("already_guessed", self.guess, a, self.answer())
        self.assertEqual(self.g.status, "playing")
        st = self.g.state(self.now, b)
        self.assertEqual([p["out"] for p in st["players"]], [True, False, False])

    def test_everyone_out_ends_round(self):
        tokens = self.started()
        for t in tokens:
            self.guess(t, self.wrong())
        self.g.tick(self.now)
        self.assertEqual((self.g.status, self.g.round.end_reason), ("answer", "all_out"))
        self.assertEqual(self.g.round.points, 0)

    def test_timeout_after_grace(self):
        self.started()
        self.advance(rules.round_deadline(0) - 1)
        self.assertEqual(self.g.status, "playing")
        self.advance(1)
        self.assertEqual((self.g.status, self.g.round.end_reason), ("answer", "timeout"))

    def test_wrong_round_id_or_long_guess(self):
        a, *_ = self.started()
        self.assertRefused("round_not_open", self.g.guess, self.now, a, "0" * 16, "dog")
        self.assertRefused("guess_too_long", self.guess, a, "w" * 41)
        self.assertRefused("bad_guess", self.guess, a, 42)

    def test_answer_shown_then_next_round(self):
        a, *_ = self.started()
        self.guess(a, self.answer())
        first = self.g.round.id
        self.advance(ANSWER_MS - 1)
        self.assertEqual(self.g.status, "answer")
        self.advance(1)
        self.assertEqual((self.g.status, self.g.round.number), ("countdown", 2))
        self.assertNotEqual(self.g.round.id, first)
        self.assertTrue(all(p.guess is None for p in self.g.players))


class TestDealing(GameTest):
    """Rounds are dealt from decks, so games don't repeat each other."""

    def games(self, n):
        plans = []
        for _ in range(n):
            self.g._plan_game()
            plans.append(list(self.g.plan))
        return plans

    def test_every_category_before_any_repeats(self):
        all_categories = {c.category for c in CLIPS}
        for seed in range(20):
            self.g = Game(CLIPS, CATEGORIES, rng=random.Random(seed))
            per_game = self.g.total_rounds
            games = self.games(-(-len(all_categories) // per_game))   # enough games to cover all
            for game in games:
                self.assertEqual(len({c.category for c in game}), per_game)   # no repeats in a game
            # the first rounds, one per category, are every one of them
            dealt = [c.category for game in games for c in game][:len(all_categories)]
            self.assertEqual(set(dealt), all_categories)

    def test_every_category_equally_often(self):
        """Also when a deck runs out part-way through a game (more than 10
        categories, not a multiple of 10)."""
        for n in (11, 15, 23, 30):
            clips = [replace(CLIPS[0], id=f"{c}_01", category=c) for c in sorted(CATEGORIES)[:n]]
            self.g = Game(clips, CATEGORIES, rng=random.Random(n))
            count = dict.fromkeys(sorted(CATEGORIES)[:n], 0)
            for game in self.games(50):
                self.assertEqual(len({c.category for c in game}), 10)
                for clip in game:
                    count[clip.category] += 1
                self.assertLessEqual(max(count.values()) - min(count.values()), 1, n)

    def test_every_clip_of_a_category_before_any_repeats(self):
        dealt: dict[str, list[str]] = {}
        for game in self.games(40):
            for clip in game:
                dealt.setdefault(clip.category, []).append(clip.id)
        for category, ids in dealt.items():
            n = len({c.id for c in CLIPS if c.category == category})
            for start in range(0, len(ids) - n + 1, n):
                self.assertEqual(len(set(ids[start:start + n])), n, category)


class TestWholeGame(GameTest):
    def test_ten_rounds_distinct_categories_then_final_and_again(self):
        a, b = self.started(2)
        seen = []
        for n in range(1, 11):
            self.assertEqual((self.g.round.number, self.g.status), (n, "playing"))
            seen.append(self.answer())
            self.guess(a, self.answer())          # 27 points each, at once
            self.advance(ANSWER_MS)
            if n < 10:
                self.advance(COUNTDOWN_MS)
        self.assertEqual(self.g.status, "final")
        self.assertEqual(len(set(seen)), 10)
        self.assertEqual(self.g.by_token[a].score, 270)
        for token in (a, b):                      # both phones are still here
            self.g.touch(self.now, token)
        self.assertRefused("not_leader", self.g.again, self.now, b)
        self.g.again(self.now, a)
        self.assertEqual((self.g.status, self.g.by_token[a].score), ("countdown", 0))

    def test_joining_again_after_a_lost_answer(self):
        key, other = "a" * 32, "b" * 32
        ana = self.g.join(self.now, "Ana", None, key)
        self.now += 6000
        self.assertIs(self.g.join(self.now, "Ana", None, key), ana)
        self.assertEqual(ana.last_seen, self.now)
        self.assertIs(self.g.join(self.now, "Anna", None, key), ana)      # changed the name first
        self.assertEqual([p.name for p in self.g.players], ["Anna"])
        ben = self.g.join(self.now, "Ben", None, other)
        self.assertRefused("name_taken", self.g.join, self.now, "Anna", None, other)
        self.assertRefused("name_taken", self.g.join, self.now, "Anna")
        self.assertEqual(ben.name, "Ben")
        for bad in ("", "a" * 31, "A" * 32, 5, ["a"]):
            self.assertRefused("bad_key", self.g.join, self.now, "Cy", None, bad)
        self.assertEqual(len(self.g.players), 2)

    def test_play_again_needs_two_players(self):
        a, b = self.started(2)
        self.g.status = "final"
        self.now += AWAY_MS + 1
        self.g.touch(self.now, a)                 # Ben is away
        self.assertRefused("too_few_players", self.g.again, self.now, a)
        self.assertEqual(self.g.status, "final")
        self.g.touch(self.now, b)
        self.g.again(self.now, a)
        self.assertEqual(self.g.status, "countdown")

    def test_catches_up_when_nobody_asks(self):
        self.started(2)
        self.advance(10 * 60 * 1000)   # ten minutes of silence
        self.assertEqual(self.g.status, "final")


class TestAwayAndLeader(GameTest):
    def test_leader_moves_when_away(self):
        a = self.join("Ana")
        self.now += 1
        b = self.join("Ben")
        self.now += AWAY_MS + 1
        self.g.state(self.now, b)  # Ben checks in, Ana doesn't
        self.assertTrue(self.g.state(self.now, b)["you"]["leader"])
        self.g.state(self.now, a)  # Ana back: leader again
        self.assertTrue(self.g.state(self.now, a)["you"]["leader"])

    def sleep_all(self):
        """Every phone last checked in more than AWAY_MS ago."""
        for p in self.g.players:
            p.last_seen = self.now - AWAY_MS - 1

    def test_nobody_present_ends_by_clock_not_all_out(self):
        self.started(2)
        self.sleep_all()
        self.advance(1000)
        self.assertEqual(self.g.status, "playing")   # not ended as "everyone out"
        self.advance(rules.round_deadline(0))
        self.assertEqual(self.g.round.end_reason, "timeout")

    def test_returning_player_is_not_away_during_catch_up(self):
        a, b = self.started(2)
        self.guess(b, self.wrong())          # Ben is out (and present)
        self.g.by_token[a].last_seen = self.now - AWAY_MS - 1   # Ana's phone asleep
        self.now += 1000
        self.g.touch(self.now, a)            # Ana's phone wakes up
        self.g.tick(self.now)
        self.assertEqual(self.g.status, "playing")   # Ana can still guess
        self.assertTrue(self.guess(a, self.answer()))

    def test_away_players_dont_block_all_out(self):
        a, b, c = self.started()
        self.now += AWAY_MS + 1
        self.g.state(self.now, a)
        self.g.state(self.now, b)
        self.guess(a, self.wrong())
        self.guess(b, self.wrong())
        self.g.tick(self.now)
        self.assertEqual(self.g.round.end_reason, "all_out")


class TestSecrecy(GameTest):
    """Spec section 5: phones get nothing that names the sound, and no
    sound before its countdown."""

    def test_state_lists_every_sound_to_suggest(self):
        a = self.join("Ana")
        self.assertEqual(self.g.state(self.now, a)["choices"], LABELS)

    def test_state_during_reveal_has_no_answer(self):
        a, b, _ = self.started()
        self.guess(b, self.wrong())
        state = self.g.state(self.now, a)
        # The list for suggestions names every category, the same in every state, so it
        # tells nothing about this round; everything else must not name it.
        self.assertEqual(state.pop("choices"), LABELS)
        text = json.dumps(state)
        clip = self.g.round.clip
        for secret in (clip.id, clip.category, clip.description, clip.credit, self.answer(), self.wrong()):
            self.assertNotIn(secret, text)
        self.assertNotIn("answer", self.g.state(self.now, a))
        for p in self.g.state(self.now, a)["players"]:
            self.assertNotIn("token", p)

    def test_answer_revealed_after_round(self):
        a, b, _ = self.started()
        self.guess(b, self.wrong())
        self.guess(a, self.answer())
        ans = self.g.state(self.now, a)["answer"]
        self.assertEqual(ans["category"], self.answer())
        self.assertEqual([g["correct"] for g in ans["guesses"]], [False, True])

    def test_audio_from_the_countdown_and_only_for_players(self):
        a = self.join("Ana"); self.join("Ben")
        self.g.start(self.now, a)
        rid = self.g.round.id
        self.assertEqual(self.g.audio(self.now, a, rid), self.g.round.clip.audio)
        self.assertRefused("bad_token", self.g.audio, self.now, "x", rid)
        self.assertRefused("no_such_round", self.g.audio, self.now, a, "0" * 16)
        self.advance(COUNTDOWN_MS)
        self.guess(a, self.answer())
        self.assertEqual(self.g.audio(self.now, a, rid), self.g.round.clip.audio)   # answer: still playing
        self.advance(ANSWER_MS)
        self.assertRefused("no_such_round", self.g.audio, self.now, a, rid)         # the next round now


if __name__ == "__main__":
    unittest.main()
