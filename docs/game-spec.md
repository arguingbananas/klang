# Klang: game specification

A party guessing game for phones on the same Wi-Fi. Each round, every phone plays the same everyday sound. The first
player to name it scores, and the sooner, the more points.

## 1. Overview

- **One small server, everyone on their own phone.** One player runs the server on a computer. Everyone opens the
  address it prints. No app, no account and no internet connection.
- **Every phone plays the sound**, in time with the others.
- **The server is the referee.** It runs the clock, checks guesses and decides who was first.
- **Small and dependency-free.** Standard-library Python and plain JavaScript with no build step.

## 2. Rules

### 2.1 A round

1. A 3-second countdown.
2. The sound plays, clean and whole, and repeats with a short pause until the round ends.
3. The first correct guess wins the round.

### 2.2 Guesses

One guess per sound. A wrong guess puts that player out until the next sound. Others see **that** they guessed wrong,
not **what** they guessed; every guess is shown when the round ends.

While someone types, up to six sounds with a word starting that way are offered as buttons: "ch" offers a chainsaw and
a church bell. Tapping one guesses it at once. Any other words can be typed in full and sent with Guess.

### 2.3 Points

A correct guess scores 27 points at once, one less for every 0.7 seconds that pass, and never less than 1. Nobody else
scores in that round, and wrong guesses cost nothing.

### 2.4 End of a round

A round ends when someone is right, when everyone still in has guessed wrong, or 5 seconds after the points reach 1
(23.2 seconds in all). The answer, the winner and every guess are shown for 5 seconds.

### 2.5 A game

- 10 rounds, or one per category if fewer categories have a sound.
- Categories and sounds are dealt like shuffled decks that carry over between games while the server runs: nothing comes
  up twice until everything else has come up.
- 2 to 8 players, for **Play again** too. The first to join leads: they start the game and choose **Play again**.
- Someone who opens the page during a game plays from the next one.
- A phone that reloads or loses Wi-Fi gets its place and score back. After 30 seconds without contact a player counts as
  away: they no longer hold up a round, the lead passes on, and a newcomer may take their place if the game is full.

## 3. Constants

| Constant | Value | Where |
|---|---|---|
| `START_POINTS` | 27 | `rules.py` |
| `POINT_INTERVAL_MS` | 700 | `rules.py` |
| `GRACE_MS` | 5000 | `rules.py` |
| `COUNTDOWN_MS` | 3000 | `game.py` |
| `ANSWER_MS` | 5000 | `game.py` |
| `AWAY_MS` | 30000 | `game.py` |

## 4. Checking guesses

1. **Tidy up:** lowercase, punctuation to spaces, "a", "an" and "the" dropped.
2. **Word forms:** "knocks", "knocked" and "knocking" all read as "knock". A few words only look like forms of another
   ("drawer" isn't someone who draws) and are kept as they are: `OWN_WORDS` in `rules.py`.
3. **Typos:** a word that isn't known may be one letter off a known word of 5 letters or more.
4. **Phrases:** a category's label or synonym counts wherever it appears in the guess as whole words. A longer match
   beats a shorter one inside it: "soda can" is a can, not soda.
5. **Shared terms:** a term listed in `shared` in `data/categories.json` fits several sounds and counts for any of them:
   "click" is right for a pen, a mouse, a light switch or a camera.
6. **Each term narrows the guess.** "Clicking a mouse" can only be the mouse. "Dog or cat" fits nothing, so listing
   answers is wrong. A term found only by correcting a typo never rules out one spelled right: a "copper coin" is a coin,
   not a popper. ("Chiken door" is still a chicken: the words listed in `loose`,
   below, give way even to a misspelled name, unless that is listed too: a "trail" is not a "train".)
7. **Background words:** a single word that isn't in the name of its sound, like "coffee" for a blender, counts on its
   own but never rules out what the rest of the guess names: "pouring coffee" is pouring. The same goes for a few terms
   that are in a name but often come up beside other sounds: `loose` in `data/categories.json`, like "snow" and "door".
   A sound's whole name ("rain") outlasts such words. A guess is read one way only, so extra words never add an answer.
8. **Sound-alikes:** `also` lists other categories whose names count for this one, because players can't fairly be
   expected to tell them apart: "goose" is right for a duck, and "coffee grinder" for a blender. It need not go both
   ways: "dog" is right for a howling wolf, but "wolf" isn't for a barking dog. A guess may mix the two: "angry dog
   barking" is right for a barking dog, although "angry dog" is a name for the growling one.

Unit tests check the word list: a term may belong to two categories only if it is in `shared`, every term on its own
means only its own categories, and no label is shared. `tests/everyday_guesses.txt`
holds guesses people are likely to type, which must all count.

A category should pass the "blindfolded kitchen test": most people can name the sound in one to three words after
hearing it once.

## 5. Keeping the answer secret

During a round, phones know the sound only by a random round id. The server never sends its name, category or credit
until the answer. Sound files carry no title or other metadata.

**Limits.** Phones fetch the sound during the countdown so that all of them can start together, so someone with
developer tools could hear it up to 3 seconds early. They could also compare it with the public files in `data/sounds/`.
Klang is a game among friends, so this is accepted.

## 6. Architecture

### 6.1 HTTP API

POST bodies are JSON (`Content-Type: application/json` is required), at most 1 KB. Phones ask for `/state` every 250 ms.

| Method and path | Body | Does |
|---|---|---|
| `GET /`, `/play.js`, `/clock.js`, `/suggest.js`, `/play.css`, `/js/player.js` | | The phone page |
| `GET /state?token=…` | | The game as this player should see it |
| `GET /round/<id>/audio?token=…` | | The round's sound (AAC in MP4), from the countdown on, for players only |
| `POST /join` | `{name, key}` or `{token}` | Join, or rejoin with a stored token; returns `{token, playerId}`. The phone makes up `key` (32 hex digits): the same key again, after a lost answer, gives the same player |
| `POST /start` | `{token}` | Leader only: start |
| `POST /guess` | `{token, roundId, guess}` | One guess, at most 40 characters; returns `{correct}` |
| `POST /again` | `{token}` | Leader only: play again |

`status` is `lobby`, `countdown`, `playing`, `answer` or `final`.

### 6.2 Protections

The server listens on the home network and assumes it is trusted. It gives each player a random token, so no phone can
act as another; accepts only small JSON bodies; answers only requests addressed to an IP address, `localhost` or the
computer's own name (against DNS rebinding); shows names and guesses as text, never HTML; and serves only the phone
page, its scripts and the API. It doesn't log requests, names or guesses, and keeps everything in memory only.

### 6.3 Sound on phones

- Browsers allow sound only after a tap, so the Join button turns it on. When it is off, for example after a reload,
  the page asks for a tap, in the lobby too.
- The page also asks when the browser says the sound is on but its clock stands still, so nothing is heard. The tap then
  starts the sound afresh.
- On iPhones the page asks for the "playback" audio session, so the silent switch shouldn't mute the game (iOS 17 or
  newer).
- Each phone works out the server's clock from its quickest recent check-ins and starts every repeat by it. If it is
  clearly out of step (by over 0.15 seconds, for example after a phone call), it starts the sound again in the right place.
- Sounds are AAC in `.m4a` files, which iPhones and Android phones both play. Ogg needs iOS 18.4.
  A few open-source Chromium builds have no AAC; there the page says it can't play the sound.

### 6.4 The sound pipeline

`pipeline/build.py` checks every entry and license before it writes anything. It then trims, mixes to mono, aims for
-16 LUFS, limits peaks to about -1 dBTP and encodes. Very short, sharp sounds stay quieter than the target, because
their peaks reach the limit first; the build reports them.

## 7. Hard mode (an experiment)

Not in the game yet: only on the listening page, to find settings worth playing. Each hides part of the sound at the
start and gives it back over `secs` seconds.

| Setting | Meaning | Plain | Range |
|---|---|---|---|
| `cutoff` | Low-pass filter: where it starts, in Hz | 20000 | 100 to 20000 |
| `noise` | Pink noise over the sound | 0 | 0 to 1 |
| `window` | Seconds heard on the first repeat; each repeat plays more | 0 (all) | 0 to 10 |
| `reverb` | Echo that dries out | 0 | 0 to 1 |
| `rate` | Speed and pitch; stays the same | 1 | 0.5 to 2 |
| `rev` | Backwards; stays the same | 0 | 0 or 1 |
| `secs` | Time until nothing is hidden; 0 = never | 20 | 0 to 60 |

## 8. Later

- **Sounds for every category, four or five of each**, on different surfaces where it matters (a coin on wood,
  tile or metal). A small set is what made Skugga repetitive.
- Hard mode in the game, once the listening page shows what's fun.
- A shared-screen mode, and a QR code for joining.
