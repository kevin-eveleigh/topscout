# TopScout

An exact co-coach for Scorito TopCoach, the Eredivisie fantasy game. Every week it tells a small, invite-only group of players which eleven to field, who to captain, which score to predict and whether a golden sub is worth its bonus. Each of those answers is a proven optimum from an integer program, not a guess from sampling.

**Start here: [TopScout behind the scenes](https://topscout.keyup.nl/docs/behind-the-scenes/)**, a short tour of what it does, how it runs, how the numbers are made and checked, and the choices behind it. Its source is in [`docs/behind-the-scenes/`](docs/behind-the-scenes/).

Built from 22 September 2026 by one developer working with Claude Code, in vertical slices that each ended with something running in production.

## Highlights

- **Exact solver.** Squad, lineup, captain and transfer decisions are mixed-integer programs solved with HiGHS. The hardest draft (430 players × 13 rounds) solves to proof in about 8 s. See [`engine/`](engine/).
- **A backtest gate for every model change.** Projections are rebuilt as of each past deadline with no look-ahead ([`docs/leakage-audit.md`](docs/leakage-audit.md)) and have to beat the current model on identical rounds before they go live ([`docs/backtest.md`](docs/backtest.md)).
- **Raw-first ingest.** Every fetched payload is stored before it is parsed, so parsers are versioned and can be re-run over history. Scorito is fetched by a small residential agent; four other sources run server-side.
- **An LLM news layer with checks in code.** Club news from Dutch outlets is read by Claude into short quoted claims. Code checks every quote against the source, and a claim stays a rumour until its source has earned trust ([`docs/designs/news-layer.md`](docs/designs/news-layer.md)).
- **Run like a real service.** CI with lint, import contracts and fast tests on every push; image builds and deploys with automatic rollback; pre-deploy dumps, dead-man alerts and a queue watchdog ([`docs/runbook.md`](docs/runbook.md)).

## Stack

Python 3.13 (FastAPI, SQLAlchemy + Alembic, Procrastinate queues on Postgres, HiGHS via `highspy`, the Anthropic SDK), a React 19 + TypeScript + Vite PWA with TanStack Query, Telegram alerts, and Docker Compose behind Caddy on a single VPS. The admin pages are reachable only over Tailscale.

## Layout

- `engine/`: pure Python package (`import engine`) with the HiGHS models and the season `Ruleset`. It never imports DB, network or web code; `uv run lint-imports` enforces that.
- `scripts/`: throwaway tooling (the slice-1 export from the legacy Laravel SQLite).
- `topscout/`: the app. `core` (models, migrations), `ingest` (fetch side `ingest.sources`, versioned `ingest.parsers`, reparse, ruleset parity), `api` (`/healthz`, `/ingest`, the Tailscale-only `/admin`), `worker` (queues, server-side sources, staleness, live projection runs), `agent` (the residential Scorito fetcher: `topscout agent …`), `projections` (the as-of data layer, model v1, the identical-fold backtest gate: `topscout backtest …`).
- `web/`: the React PWA (week page, player explanations, golden-sub calculator, squad and lineup editors).
- `docs/`: the behind-the-scenes site, design docs, spike results, the game-rule / bookmarklet checklist, the leakage audit, the projection gate (`backtest.md`) and the runbook (deploys, ingest, the agent, projections).

## Running it

Tests need a local Postgres: `docker compose up -d db`.

```bash
uv sync
uv run pytest
uv run lint-imports
uv run ruff check .
```

CI (`.github/workflows/ci.yml`) runs lint, the import contracts and the fast tests on every push, and on `main` builds the image and deploys it (see `docs/runbook.md`). The slow solver suite (golden run-365 solves, determinism ×20) runs separately in `engine-slow.yml`: when the engine or the lock file changes, weekly, and on demand. Locally: `uv run pytest -m slow`.

## Note

This is a personal project for a private league; it is not affiliated with Scorito. The test fixtures contain a small number of recorded responses from the sources it reads, kept only so the parsers can be tested.
