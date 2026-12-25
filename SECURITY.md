# Security policy

## Reporting a vulnerability

Please report security issues privately:
**[Report a vulnerability](https://github.com/arguingbananas/klang/security/advisories/new)** (the repository's Security
tab). Please don't open a public issue. Say what you found, how to reproduce it, and what an attacker could do with it.
You should get a first reply within a week.

Only the latest commit on `main` is supported.

## What Klang defends against

The game server is for a trusted home network. It has no HTTPS and no password: anyone on the network can join, and
traffic can be read there. Don't open its port to the internet.

Within that, these are bugs worth reporting:

- one player acting as another, or learning the answer from the server before the round ends (other than the limits in
  [docs/game-spec.md](docs/game-spec.md), section 5);
- another website reaching the game through a player's browser;
- the server sending any file other than the phone page and the current sound;
- names, guesses or sound data running as script in a page;
- the pipeline accepting a changed download or a license it should refuse;
- secrets or personal information in the repository.
