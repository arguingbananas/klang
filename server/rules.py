"""Klang's game rules as pure functions: checking guesses, timing, scoring
and when a round ends. See docs/game-spec.md, sections 2 to 4.

Standard library only. Nothing here does I/O except load_categories(), so
the server and the tests can use these functions directly.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

# --- Timing and scoring (spec section 3) ----------------------------------

START_POINTS = 27
POINT_INTERVAL_MS = 700
GRACE_MS = 5000


def points_at(now_ms: int, t0_ms: int) -> int:
    """Points for a correct guess at server time now_ms in a round whose
    sound started at t0_ms: START_POINTS at first, one less every
    POINT_INTERVAL_MS, never below 1. 0 before the start."""
    if now_ms < t0_ms:
        return 0
    return max(1, START_POINTS - (now_ms - t0_ms) // POINT_INTERVAL_MS)


def round_deadline(t0_ms: int) -> int:
    """Server time at which an unanswered round ends: GRACE_MS after the
    points reach 1."""
    return t0_ms + (START_POINTS - 1) * POINT_INTERVAL_MS + GRACE_MS


def round_end_reason(now_ms: int, t0_ms: int, *, answered: bool, players_in: int) -> str | None:
    """Why the round is over, or None if it isn't (spec section 2.4).

    answered: someone has guessed correctly.
    players_in: players present (not away) who haven't guessed wrong yet.
    """
    if answered:
        return "answered"
    if players_in <= 0:
        return "all_out"
    if now_ms >= round_deadline(t0_ms):
        return "timeout"
    return None


# --- Checking guesses (spec section 4) ------------------------------------

MAX_GUESS_CHARS = 40
TYPO_MIN_LETTERS = 5
FORM_MIN_LETTERS = 4
FILLER_WORDS = frozenset({"a", "an", "the"})
SUFFIXES = ("ing", "ed", "er", "es", "s")
# Words that only look like another word with an ending: a drawer isn't
# someone who draws. They keep their own form.
OWN_WORDS = frozenset({"bowling", "cracker", "drawer", "lighter", "popper", "shutter", "toaster"})

_NOT_WORD = re.compile(r"[^a-z0-9 ]+")
_SPACES = re.compile(r" +")


def normalize(text: str) -> str:
    """Lowercase; anything but letters, digits and spaces becomes a space;
    spaces collapsed; trimmed."""
    text = _NOT_WORD.sub(" ", text.lower())
    return _SPACES.sub(" ", text).strip()


def within_one_edit(a: str, b: str) -> bool:
    """True if a and b differ by at most one inserted, deleted or changed
    character."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b, strict=True)) == 1
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def word_forms(word: str):
    """The word, then what it might be with an ending taken off: "knocks" ->
    "knock", "stapler" -> "staple", "zipping" -> "zip". Words under
    FORM_MIN_LETTERS letters, and bases under 3, are left alone ("saws" reads
    as "saw", but "as" stays "as")."""
    yield word
    if len(word) < FORM_MIN_LETTERS or word in OWN_WORDS:
        return
    for suffix in SUFFIXES:
        if word.endswith(suffix):
            base = word[:-len(suffix)]
            if len(base) < 3:
                continue
            yield base
            yield base + "e"
            if base[-1] == base[-2]:
                yield base[:-1]


@dataclass(frozen=True)
class _Match:
    start: int  # first guess word covered
    end: int    # one past the last guess word covered
    category: str

    def inside(self, other: "_Match") -> bool:
        """Strictly inside other's span (shorter, and covered by it)."""
        return (other.start <= self.start and self.end <= other.end
                and (other.end - other.start) > (self.end - self.start))


@dataclass(frozen=True)
class Category:
    label: str                  # what players see
    synonyms: tuple[str, ...]
    domain: str = ""
    tier: str = ""

    @property
    def terms(self) -> tuple[str, ...]:
        """Everything that names this category."""
        return (self.label, *self.synonyms)


class GuessChecker:
    """Checks guesses against each category's label and synonyms."""

    def __init__(self, categories: dict[str, Category]):
        raw_terms = [(normalize(term).split(), category)
                     for category, c in categories.items() for term in c.terms]
        # Every word that appears in a name or synonym, as written.
        self.known_words = {w for words, _ in raw_terms for w in words}
        # Each name and synonym as a tuple of base words (see base()),
        # without filler words. Duplicates within a category are dropped.
        self.terms: list[tuple[tuple[str, ...], str]] = []
        for words, category in raw_terms:
            key = (self.base_words(words), category)
            if key[0] and key not in self.terms:
                self.terms.append(key)
        # Known words long enough to forgive one typo.
        self.typo_words = sorted(w for w in self.known_words if len(w) >= TYPO_MIN_LETTERS)

    def base(self, word: str) -> str | None:
        """The shortest form of a word (word_forms) that is a known word, so
        "knocks", "knocked" and "knocking" all read as "knock". None if no form
        is known."""
        known = [f for f in word_forms(word) if f in self.known_words]
        return min(known, key=len) if known else None

    def base_words(self, words: list[str]) -> tuple[str, ...]:
        return tuple(self.base(w) or w for w in words if w not in FILLER_WORDS)

    def _readings(self, word: str) -> set[str]:
        """What a guess word can stand for, as base words: its own base if it
        has one (exact wins, so it is never typo-matched), otherwise the bases
        of known words one typo away, if it is long enough. Empty if none."""
        b = self.base(word)
        if b is not None:
            return {b}
        if len(word) < TYPO_MIN_LETTERS:
            return set()
        return {self.base(w) for w in self.typo_words if within_one_edit(word, w)}

    def matches(self, guess: str) -> set[str]:
        """The categories a guess could mean, after the spec's rules. Each
        term found narrows it: "click" may be a pen or a mouse, "mouse click"
        only a mouse, and "dog or cat" is nothing, so it is wrong. A word that
        is only a typo away from a term may narrow it too, but never rules out
        what the rest of the guess says ("a copper coin" isn't a popper)."""
        words = [w for w in normalize(guess[:MAX_GUESS_CHARS]).split() if w not in FILLER_WORDS]
        readings = [self._readings(w) for w in words]
        found: list[_Match] = []
        # Names and synonyms, as whole words, in any of their forms.
        for term, category in self.terms:
            n = len(term)
            for i in range(len(words) - n + 1):
                if all(term[k] in readings[i + k] for k in range(n)):
                    found.append(_Match(i, i + n, category))
        # A match inside a longer one doesn't count ("pop" in "pop tab").
        kept = [m for m in found if not any(m.inside(o) for o in found)]
        by_span: dict[tuple[int, int], set[str]] = {}
        for m in kept:
            by_span.setdefault((m.start, m.end), set()).add(m.category)
        if not by_span:
            return set()
        exact = [cats for (start, end), cats in by_span.items()
                 if all(self.base(w) is not None for w in words[start:end])]
        return set.intersection(*by_span.values()) or (set.intersection(*exact) if exact else set())

    def is_correct(self, guess: str, answer: str) -> bool:
        """Correct if the answer is what the guess names, or one of the
        categories that share the term it uses."""
        return answer in self.matches(guess)


def load_categories(path: str | Path) -> dict[str, Category]:
    """Read data/categories.json, by category id."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return {cid: Category(c["label"], tuple(c["synonyms"]), c["domain"], c["tier"])
            for cid, c in data["categories"].items()}
