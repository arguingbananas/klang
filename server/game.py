"""The game: players, lobby, rounds and guesses, held in memory.

See docs/game-spec.md, sections 2, 5 and 6. Everything takes the current
server time in milliseconds as an argument (`now`), so the whole game can
be tested without real waiting. The HTTP layer (klang_server.py) calls
these methods under one lock.
"""
from __future__ import annotations

import json
import random
import re
import secrets
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

import rules

COUNTDOWN_MS = 3000
ANSWER_MS = 5000
AWAY_MS = 30_000
ROUNDS = 10
MIN_PLAYERS = 2
MAX_PLAYERS = 8
MAX_NAME_CHARS = 16


class GameError(Exception):
    """A request the game refuses. `status` is the HTTP status to answer."""

    def __init__(self, status: int, code: str):
        super().__init__(code)
        self.status = status
        self.code = code


# --- Sounds ----------------------------------------------------------------

@dataclass(frozen=True)
class Clip:
    id: str
    category: str
    description: str
    credit: str
    audio: bytes = field(repr=False)


def load_clips(data_dir: Path) -> list[Clip]:
    """Every sound in data/sounds/index.json, with its audio in memory."""
    folder = data_dir / "sounds"
    index = json.loads((folder / "index.json").read_text(encoding="utf-8"))
    return [Clip(s["id"], s["category"], s["description"], s["credit"], (folder / s["file"]).read_bytes())
            for s in index["sounds"]]


# --- Players and rounds ------------------------------------------------------

@dataclass
class Player:
    id: int
    name: str
    token: str
    joined_at: int
    last_seen: int
    score: int = 0
    waiting: bool = False      # joined during a game; plays from the next one
    key: str | None = None     # the phone's own id for its join, if it sent one
    guess: str | None = None   # this round's guess, if any
    guess_correct: bool = False

    def away(self, now: int) -> bool:
        return now - self.last_seen > AWAY_MS


@dataclass
class Round:
    number: int                # 1-based
    clip: Clip
    id: str                    # random; all phones see of the clip's identity
    t0: int                    # the sound starts (after the countdown)
    ended_at: int | None = None
    end_reason: str | None = None
    winner_id: int | None = None
    points: int = 0
    guesses: list[tuple[int, str, bool]] = field(default_factory=list)  # player id, text, correct


def clean_name(name: object) -> str:
    """A display name: printable characters only, spaces collapsed, 1 to 16
    characters. Raises GameError for anything else."""
    if not isinstance(name, str):
        raise GameError(400, "bad_name")
    name = "".join(c for c in unicodedata.normalize("NFC", name)
                   if unicodedata.category(c)[0] not in "CZ" or c == " ")
    name = " ".join(name.split())
    if not 1 <= len(name) <= MAX_NAME_CHARS:
        raise GameError(400, "bad_name")
    return name


JOIN_KEY = re.compile(r"[0-9a-f]{32}")


class Game:
    def __init__(self, clips: list[Clip], categories: dict[str, rules.Category], *,
                 rng: random.Random | None = None, rounds: int = ROUNDS):
        self.clips = clips
        self.categories = categories
        self.checker = rules.GuessChecker(categories)
        self.rng = rng or random.SystemRandom()
        self.total_rounds = min(rounds, len({c.category for c in clips}))
        self.players: list[Player] = []
        self.by_token: dict[str, Player] = {}
        self.left_names: dict[int, str] = {}   # players whose place was given away
        self._next_id = 1
        self.status = "lobby"
        self.round: Round | None = None
        self.plan: list[Clip] = []
        # Decks dealt from across games, so nothing repeats until everything
        # else has come up: categories not yet played in this cycle, and per
        # category its clips not yet played.
        self.by_category: dict[str, list[Clip]] = {}
        for clip in clips:
            self.by_category.setdefault(clip.category, []).append(clip)
        self.category_deck: list[str] = []
        self.clip_decks: dict[str, list[Clip]] = {}

    # --- helpers

    def player(self, token: object) -> Player:
        p = self.by_token.get(token) if isinstance(token, str) else None
        if p is None:
            raise GameError(403, "bad_token")
        return p

    def leader(self, now: int) -> Player | None:
        """The earliest-joined present player, preferring those not waiting."""
        present = [p for p in self.players if not p.away(now)]
        playing = [p for p in present if not p.waiting]
        return (playing or present or [None])[0]

    def _players_in(self, now: int) -> int:
        """Present players who can still guess. If nobody is present at all
        (every phone asleep), nobody has guessed wrong either, so report one:
        the round then ends by the clock, not as 'everyone out'."""
        present = [p for p in self.players if not p.waiting and not p.away(now)]
        if not present:
            return 1
        return sum(1 for p in present if p.guess is None)

    def touch(self, now: int, token: object) -> None:
        """Note that a phone checked in. Call before tick(), so a returning
        player isn't treated as away while the game catches up."""
        p = self.by_token.get(token) if isinstance(token, str) else None
        if p is not None:
            p.last_seen = now

    def _plan_game(self) -> None:
        """Deal this game's rounds: categories from a shuffled deck, so every
        category comes up once before any comes up again (across games, for
        as long as the server runs), and a game never repeats one; and for
        each, the next clip from that category's own shuffled deck."""
        categories: list[str] = []
        while len(categories) < self.total_rounds:
            if not self.category_deck:
                self.category_deck = sorted(self.by_category)
                self.rng.shuffle(self.category_deck)
            # A new deck may start part-way through a game: what this game has
            # already had stays in the deck for the next one.
            card = max(i for i, c in enumerate(self.category_deck) if c not in categories)
            categories.append(self.category_deck.pop(card))
        self.plan = [self._next_clip(c) for c in categories]

    def _next_clip(self, category: str) -> Clip:
        deck = self.clip_decks.get(category)
        if not deck:
            deck = list(self.by_category[category])
            self.rng.shuffle(deck)
            self.clip_decks[category] = deck
        return deck.pop()

    def _start_round(self, number: int, now: int) -> None:
        clip = self.plan[number - 1]
        self.round = Round(number, clip, secrets.token_hex(8), now + COUNTDOWN_MS)
        for p in self.players:
            p.guess, p.guess_correct = None, False
        self.status = "countdown"

    def _end_round(self, now: int, reason: str) -> None:
        self.round.ended_at, self.round.end_reason = now, reason
        self.status = "answer"

    # --- time passing

    def tick(self, now: int) -> None:
        """Advance countdown -> playing -> answer -> next round or final, as
        far as `now` allows (several steps if nobody asked for a while)."""
        for _ in range(4 * ROUNDS + 4):  # bounded: 3 steps per round at most
            r = self.round
            if self.status == "countdown" and now >= r.t0:
                self.status = "playing"
            elif self.status == "playing":
                reason = rules.round_end_reason(now, r.t0, answered=r.winner_id is not None,
                                                players_in=self._players_in(now))
                if reason is None:
                    return
                end = min(now, rules.round_deadline(r.t0)) if reason == "timeout" else now
                self._end_round(end, reason)
            elif self.status == "answer" and now >= r.ended_at + ANSWER_MS:
                if r.number < self.total_rounds:
                    self._start_round(r.number + 1, r.ended_at + ANSWER_MS)
                else:
                    self.status = "final"
            else:
                return

    # --- actions

    def join(self, now: int, name: object, token: object = None, key: object = None) -> Player:
        if isinstance(token, str) and token in self.by_token:
            p = self.by_token[token]       # reconnecting
            p.last_seen = now
            return p
        name = clean_name(name)
        if key is not None and not (isinstance(key, str) and JOIN_KEY.fullmatch(key)):
            raise GameError(400, "bad_key")
        # The same join sent again, because its answer got lost: same player.
        # The name may have been changed in between.
        same = next((p for p in self.players if key is not None and p.key == key), None)
        if any(p.name.casefold() == name.casefold() for p in self.players if p is not same):
            raise GameError(409, "name_taken")
        if same is not None:
            same.name, same.last_seen = name, now
            return same
        if len(self.players) >= MAX_PLAYERS:
            away = [q for q in self.players if q.away(now)]
            if not away:
                raise GameError(409, "full")
            self._remove(min(away, key=lambda q: q.last_seen))
        p = Player(self._next_id, name, secrets.token_urlsafe(16), now, now,
                   waiting=self.status != "lobby", key=key)
        self._next_id += 1
        self.players.append(p)
        self.by_token[p.token] = p
        return p

    def _remove(self, p: Player) -> None:
        """Give an away player's place to someone new. Their name stays in
        this round's answer; their phone, if it comes back, must join again."""
        self.players.remove(p)
        del self.by_token[p.token]
        self.left_names[p.id] = p.name

    def _require_leader(self, now: int, token: object) -> Player:
        p = self.player(token)
        if p is not self.leader(now):
            raise GameError(403, "not_leader")
        return p

    def _require_enough_players(self, now: int) -> None:
        if sum(1 for p in self.players if not p.away(now)) < MIN_PLAYERS:
            raise GameError(409, "too_few_players")

    def start(self, now: int, token: object) -> None:
        self._require_leader(now, token)
        if self.status != "lobby":
            raise GameError(409, "not_in_lobby")
        self._require_enough_players(now)
        self._plan_game()
        self._start_round(1, now)

    def again(self, now: int, token: object) -> None:
        self._require_leader(now, token)
        if self.status != "final":
            raise GameError(409, "not_final")
        self._require_enough_players(now)
        for p in self.players:
            p.score, p.waiting = 0, False
        self._plan_game()
        self._start_round(1, now)

    def guess(self, now: int, token: object, round_id: object, text: object) -> bool:
        p = self.player(token)
        p.last_seen = now
        if not isinstance(text, str) or not isinstance(round_id, str):
            raise GameError(400, "bad_guess")
        if len(text) > rules.MAX_GUESS_CHARS:
            raise GameError(400, "guess_too_long")
        r = self.round
        if self.status != "playing" or r is None or round_id != r.id:
            raise GameError(409, "round_not_open")
        if p.waiting:
            raise GameError(409, "waiting_for_next_game")
        if p.guess is not None:
            raise GameError(409, "already_guessed")
        correct = self.checker.is_correct(text, r.clip.category)
        p.guess, p.guess_correct = text, correct
        r.guesses.append((p.id, text, correct))
        if correct:
            r.winner_id = p.id
            r.points = rules.points_at(now, r.t0)
            p.score += r.points
            self._end_round(now, "answered")
        return correct

    def audio(self, now: int, token: object, round_id: str) -> bytes:
        """The round's sound, from the countdown on, so every phone has it
        before the round starts (spec section 5)."""
        p = self.player(token)
        p.last_seen = now
        r = self.round
        if r is None or round_id != r.id or self.status not in ("countdown", "playing", "answer"):
            raise GameError(404, "no_such_round")
        return r.clip.audio

    # --- what a phone sees

    def state(self, now: int, token: object = None) -> dict:
        me = self.by_token.get(token) if isinstance(token, str) else None
        if me is not None:
            me.last_seen = now
        leader = self.leader(now)
        r = self.round
        show_answer = self.status in ("answer", "final")
        out = {
            "status": self.status,
            "serverNow": now,
            "totalRounds": self.total_rounds,
            "minPlayers": MIN_PLAYERS,
            "choices": sorted(c.label for c in self.categories.values()),   # offered while typing; not secret
            "maxPlayers": MAX_PLAYERS,
            "players": [{
                "id": p.id,
                "name": p.name,
                "score": p.score,
                "leader": p is leader,
                "away": p.away(now),
                "waiting": p.waiting,
                "out": p.guess is not None and not p.guess_correct,
            } for p in self.players],
            "you": None if me is None else {
                "id": me.id,
                "guessed": me.guess is not None,
                "waiting": me.waiting,
                "leader": me is leader,
            },
        }
        if r is not None and self.status != "lobby":
            out["round"] = {
                "number": r.number,
                "id": r.id,
                "t0": r.t0,
                "startPoints": rules.START_POINTS,
                "pointIntervalMs": rules.POINT_INTERVAL_MS,
                "deadline": rules.round_deadline(r.t0),
            }
            if show_answer:
                names = {**self.left_names, **{p.id: p.name for p in self.players}}
                out["answer"] = {
                    "category": self.categories[r.clip.category].label,
                    "endReason": r.end_reason,
                    "winner": names.get(r.winner_id),
                    "points": r.points,
                    "guesses": [{"name": names.get(pid), "guess": text, "correct": ok}
                                for pid, text, ok in r.guesses],
                    "soundId": r.clip.id,
                    "credit": r.clip.credit,
                    "nextAt": (r.ended_at + ANSWER_MS) if self.status == "answer" else None,
                }
        return out
