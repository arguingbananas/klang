# Klang

Party game for phones on home Wi-Fi: every phone plays the same everyday
sound, and the first player to name it scores. Input: data/categories.json
and data/sounds/. Output: a local web game. See README.md, docs/game-spec.md.

## Environment

Python 3.11+ (standard library only for the server and pipeline). For
development: Node 22.13+, Chrome, ffmpeg, shellcheck, and Ruff in .venv.
Setup: CONTRIBUTING.md.

## Commands

    npm run game                          # game server
    npm run serve                         # listening page
    npm test                              # after every change, seconds
    npm run check && npm run lint
    npm run smoke && npm run smoke:game   # headless Chrome
    python3 pipeline/build.py             # rebuild sounds (--check: verify only)
    npm audit                             # vulnerabilities

## Files

Required: README, LICENSE, CONTRIBUTING, SECURITY, CODE_OF_CONDUCT,
CREDITS, docs/game-spec.md, lockfile, .github/. Optional, not present:
CHANGELOG, releases. Generated, never edited by hand: data/sounds/,
CREDITS.md.

## Rules

- Never put secrets or personal data in code, logs, docs or commits.
- Sounds: only CC0, CC BY with attribution, or our own. Never Sonniss.
- Tests never use the network. No paid APIs.
- No runtime dependencies and no build step.
- Phones must not learn the answer before the round ends.

## Definition of done

Tests, smoke tests and lint pass; no new high-severity audit findings;
README and game-spec updated if behavior changed.
