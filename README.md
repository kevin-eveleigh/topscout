# TopScout

Decision support for Scorito TopCoach (Eredivisie fantasy), rebuilt around an exact solver.

- `engine/`: pure Python package (`import engine`) with the HiGHS models and the season `Ruleset`. It never imports DB, network or web code; `uv run lint-imports` enforces that.
- `scripts/`: throwaway tooling (the slice-1 export from the legacy Laravel SQLite).
- `topscout/`: the app. `core` (models, migrations), `ingest` (fetch side `ingest.sources`, versioned `ingest.parsers`, reparse, ruleset parity), `api` (`/healthz`, `/ingest`, the Tailscale-only `/admin`), `worker` (queues, server-side sources, staleness, live projection runs), `agent` (the residential Scorito fetcher: `topscout agent …`), `projections` (the as-of data layer, model v1, the identical-fold backtest gate: `topscout backtest …`).
- `docs/`: spike results, the game-rule / bookmarklet checklist, the leakage audit, the projection gate (`backtest.md`) and the runbook (deploys, ingest, the agent, projections).

```bash
uv sync
uv run pytest
uv run lint-imports
uv run ruff check .
```

CI (`.github/workflows/ci.yml`) runs lint, the import contracts and the fast tests on every push, and on `main` builds the image and deploys it (see `docs/runbook.md`). The slow solver suite (golden run-365 solves, determinism ×20) runs separately in `engine-slow.yml`: when the engine or the lock file changes, weekly, and on demand. Locally: `uv run pytest -m slow`.
