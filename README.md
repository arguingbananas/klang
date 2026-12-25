# Klang

*Klang* (Swedish and German, "sound") is a party guessing game played on phones over home Wi-Fi. Every phone plays the
same everyday sound, such as a zipper, a stapler or a barking dog. The first player to name it scores, and the sooner
they do, the more points they get.

It is the sister game of [Skugga](https://github.com/arguingbananas/skugga), where players name an action from a few
moving dots. Klang's server, phone page and tests started as Skugga's.

> [!NOTE]
> **Made with AI.** This project is being built with [Claude Code](https://claude.com/claude-code), Anthropic's AI
> coding assistant, working under my direction. Commits Claude wrote or co-wrote name it in a `Co-Authored-By` trailer.

**Status:** early. The game works, with 10 sounds so far. The word list already covers 86 kinds of sound, and the goal
is several recordings of each.

## Play

You need a computer with Python 3.11 or newer (nothing else to install), and phones on the same Wi-Fi.

```sh
git clone https://github.com/arguingbananas/klang.git
cd klang
python3 server/klang_server.py        # or: python3 server/klang_server.py PORT   (default 8766)
```

Open the address it prints on each phone, enter a name and turn the volume up. The first player to join starts the game;
it takes at least two. Each player gets one guess per sound. Guesses are free text, and synonyms, word endings and small
typos are fine. The rules are in [docs/game-spec.md](docs/game-spec.md).

The server is meant for a trusted home network: it has no HTTPS and no password. See [SECURITY.md](SECURITY.md).

## Listening page

For hearing every sound and trying hard-mode settings (muffled, noisy, cut short, echoing, backwards):

```sh
python3 -m http.server 8000 --bind 127.0.0.1     # then open http://127.0.0.1:8000/web/
```

Settings can go in the address, for example `/web/?cutoff=400&noise=0.4&rev=1#dog_bark_01`.

## Adding sounds

The built sounds are in the repository, so playing never needs this. It needs `ffmpeg` (`sudo apt install ffmpeg`).

1. Add an entry to `pipeline/sounds.toml`: which category it is, where it comes from, its license, and the original
   file's SHA-256.
2. Unless it is from Kaino.dev, which is downloaded for you, save the original as
   `data/raw/<source>/<source_id>.wav` (or `.flac`, `.aiff`, `.mp3`, `.ogg`, `.m4a`). That folder isn't committed.
3. Run `python3 pipeline/build.py`. It trims each sound, sets its loudness, encodes it, and rewrites
   `data/sounds/index.json` and `CREDITS.md`.

**Only sounds that anyone may reuse commercially are allowed:** CC0, CC BY (with attribution) and our own recordings.
The build stops on anything else. Leave out recognizable voices, music and ringtones.

| Source | Note |
|---|---|
| Your own recording | Best of all: `source = "self"`, released under CC0 |
| [Kaino.dev](https://kaino.dev/library/sfx) | CC0. The site doesn't say how its sounds were made, so listen before adding one |
| [Freesound](https://freesound.org/) | CC0 and CC BY sounds only; check each sound's page. Needs an account |
| [Lots of Sounds](https://lotsofsounds.com/) | CC0. Needs an account |
| [itch.io](https://itch.io/) | Packs marked CC0 only |

Sonniss GDC bundles can't be used: their license doesn't allow passing the sounds on as separate files, even edited.

## Layout

| Path | What it is |
|---|---|
| `server/` | `rules.py` (guesses, points, when a round ends), `game.py` (players and rounds), `klang_server.py` (HTTP) |
| `web/play/` | The phone page |
| `web/index.html`, `web/js/audition.js` | The listening page |
| `web/js/player.js` | Sound playback, shared by both pages |
| `data/categories.json` | What players can name, and the guesses that count |
| `data/sounds/` | The built sounds and `index.json` (written by the pipeline) |
| `pipeline/` | `sounds.toml` (the list of sounds) and `build.py` |
| `tests/`, `tools/` | Tests, and helpers for them |
| `docs/game-spec.md` | The game's rules and design |

Development setup and test commands are in [CONTRIBUTING.md](CONTRIBUTING.md).

## License and credits

Klang's code and documentation are under the [MIT license](LICENSE). The sounds in `data/sounds/` are not: each keeps its
own license, listed in [CREDITS.md](CREDITS.md).

Running the game needs only [Python](https://www.python.org/) (PSF License). The sounds are made with
[FFmpeg](https://ffmpeg.org/) (LGPL/GPL; not included here). Development uses [ESLint](https://eslint.org/) and
[globals](https://github.com/sindresorhus/globals) (MIT), [Puppeteer](https://pptr.dev/) (Apache 2.0),
[Ruff](https://docs.astral.sh/ruff/) and [actionlint](https://github.com/rhysd/actionlint) (MIT), and
[ShellCheck](https://www.shellcheck.net/) (GPL 3). None of them is part of Klang.
The code of conduct is the [Contributor Covenant](https://www.contributor-covenant.org/) (CC BY 4.0).

Product names in the word list, such as Velcro or Zippo, are there because players say them. They belong to their
owners, who have no connection with this project.
