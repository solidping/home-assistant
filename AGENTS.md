# AGENTS.md

Agent instructions for every coding agent. `CLAUDE.md` is a one-line `@AGENTS.md` stub: edit this file.

Home Assistant custom integration for SolidPing (`../solidping`), installed from the Marketplace (HACS before Home Assistant 2026.11). What it offers: `README.md`.

## Rules

- Live updates come from the websocket `GET /api/v1/orgs/{org}/events/ws` (protocol:
  https://docs.solidping.io/features/live-updates). It only says that something changed: refetch over REST.
  Polling is the fallback, never the main path.
- An API token belongs to one organization. A config entry is one organization, its unique id is the organization uid
  (the slug can be renamed). Entities and devices are keyed by check uid.
- A maintenance window without checks silences the whole organization: never leave one behind when setting its checks
  fails.
- No runtime dependency: `api.py` is the client, on Home Assistant's shared aiohttp session.
- Never log a token. Diagnostics carry no token, no check name and no target.
- Pausing a check is the `switch` entity, not a second action doing the same thing.
- Every text is in `translations/en.json`, and `translations/fr.json` has the same keys (tested).
- Never name a real company: use `acme`. PR titles are conventional commits.

## Commands

- Setup: `uv sync` (Python 3.14).
- `uv run pytest`: the tests run against a fake SolidPing server (`tests/conftest.py`), websocket included.
- `uv run ruff check .` and `uv run ruff format --check .`
- Try it for real: link `custom_components/solidping` into the `custom_components/` of a Home Assistant config folder.

## Releasing

Merge the `chore(release): vX.Y.Z` PR of release-please: it bumps the version in `manifest.json`, tags and creates
the GitHub release that the Marketplace offers. Never set the version by hand.

## Specs

- Active: `specs/todos/`. Done: `specs/done/YYYY/MM/`. Filename `YYYY-MM-DD-NN-title.md`.
