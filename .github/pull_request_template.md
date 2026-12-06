## What and why

<!-- What changes for a player or an operator, and why. Link the issue if there is one. -->

## Checked

- [ ] `uv run ruff check .` and the tests that cover the change (`uv run pytest -q -rs ...`)
- [ ] `uv run python tools/fixtures/generate.py --check` (if the fixture generator changed)
- [ ] Both image builds (if `data/`, `pyproject.toml` or the `Dockerfile` changed)
- [ ] Browser tests, Chromium and WebKit (if a page changed): screenshots below
- [ ] Made-up data only: no real names, accounts, hosts, keys or share links

## Release note

<!-- One to three lines a player or an operator would notice, written for them; or "none".
     The release's notes on GitHub are these sections, collected from every PR merged since
     the previous release (tools/release/release.py notes). -->

none

## Upgrading

<!-- Only when a variable, port, volume or route changes: what to do when upgrading.
     Otherwise delete this section. -->

## Not checked

<!-- What you couldn't run, and why. -->
