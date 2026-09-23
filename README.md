# TopScout

Decision support for Scorito TopCoach (Eredivisie fantasy), rebuilt around an exact solver.

- `engine/`: pure Python package (`import engine`) with the HiGHS models and the season `Ruleset`. It never imports DB, network or web code; `uv run lint-imports` enforces that.
- `scripts/`: throwaway tooling (the slice-1 export from the legacy Laravel SQLite).
- `docs/`: spike results and the game-rule / bookmarklet checklist.

```bash
uv sync
uv run pytest
uv run lint-imports
uv run ruff check .
```

CI (`.github/workflows/ci.yml`) runs lint, the import contracts and the fast tests on every push, and on `main` builds the image and deploys it (see `docs/runbook.md`). The slow solver suite (golden run-365 solves, determinism ×20) runs separately in `engine-slow.yml`: when the engine or the lock file changes, weekly, and on demand. Locally: `uv run pytest -m slow`.
