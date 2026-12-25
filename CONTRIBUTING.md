# Contributing to Klang

Thanks for your interest! The most useful help right now is **recording everyday sounds** and telling us which sounds
are hard to recognize. By taking part you agree to follow the [code of conduct](CODE_OF_CONDUCT.md).

- **Sounds.** Open an issue, or a pull request that follows "Adding sounds" in the [README](README.md#adding-sounds).
  Your own recordings are released under CC0.
- **Sound feedback, bugs and ideas.** Open an issue.
- **Code.** For anything bigger than a small fix, open an issue first.
- **Security problems.** Not in a public issue, please; see [SECURITY.md](SECURITY.md).

## Setup

You need Python 3.11+, Node 22.13+, Chromium or Chrome, `ffmpeg` and `shellcheck`:

```sh
sudo apt install ffmpeg shellcheck
python3 -m venv .venv && . .venv/bin/activate
pip install --require-hashes -r requirements-dev.txt   # Ruff, at the version CI uses
npm ci --ignore-scripts                 # ESLint and puppeteer-core
bash tools/install-actionlint.sh        # the pinned actionlint, checksum verified
```

`main` supports Python 3.11 until its end of life in October 2027, then the minimum moves up. Node is only for the
tests and lint.

## Checks

```sh
npm test                          # unit tests: a few seconds, run after every change
npm run lint                      # ESLint, Ruff, actionlint and shellcheck
npm run check                     # JavaScript syntax
npm run smoke                     # the listening page in headless Chrome
npm run smoke:game                # three phones play a short game, about 30 s
python3 pipeline/build.py --check # licenses, sounds, index and credits agree
npm audit                         # known vulnerabilities in the dev tools
```

Set `CHROME_PATH` if Chrome isn't on your `PATH`. Some Chromium builds can't play AAC, and the smoke tests fail in them. Add a folder to a smoke test to save screenshots:
`npm run smoke -- shots`. There's no code formatter; `.editorconfig` sets the indentation.

## Pull requests

- Work on a branch. `main` changes only through pull requests with every check passing, merged by rebasing.
- One change per pull request, with a short description and how you tested it. New behavior needs tests.
- The game server and pipeline use only Python's standard library, and the pages have no build step. Please keep it so.
- Don't edit `data/sounds/` or `CREDITS.md` by hand; the pipeline writes them.
- AI help is welcome: say so, name the tool in a `Co-Authored-By` trailer, and make sure you understand and have tested
  what you send.

## Privacy

This repository is public. Don't commit secrets, or anything that identifies people or machines: names, email
addresses, host names, local paths or network addresses. Consider using your
[GitHub noreply email](https://docs.github.com/en/account-and-profile/setting-up-and-managing-your-personal-account-on-github/managing-email-preferences/setting-your-commit-email-address).
Listen to recordings for voices and other private things in the background.
