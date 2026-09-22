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
