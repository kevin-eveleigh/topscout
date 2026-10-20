"""The Procrastinate app and its queues (D6).

- `alerts`: deadline and availability alerts, on its own worker, so a draft backlog can
  never delay an alert. The dead-man-switch heartbeat runs here too: if the alerts worker
  dies, the pings stop and healthchecks.io tells the owner (D5).
- `solve`: engine solves (the decision-tree batch, live misses), concurrency 2.
- `news`: the news layer's discovery, article fetches and LLM extraction (slice 7, R3),
  on its own worker, so a busy Friday of articles can't delay a projection refresh.
- `default`: everything else (ingest parsing, projections).
"""

from __future__ import annotations

from procrastinate import App, PsycopgConnector

from topscout.settings import settings

QUEUES = ("alerts", "solve", "news", "default")

app = App(
    connector=PsycopgConnector(conninfo=settings().libpq_url),
    import_paths=["topscout.worker.tasks"],
)


def run_worker(queues: list[str] | None = None) -> None:
    unknown = set(queues or ()) - set(QUEUES)
    if unknown:
        raise SystemExit(f"unknown queue(s): {sorted(unknown)}; known: {list(QUEUES)}")
    concurrency = 2 if queues == ["solve"] else 1
    with app.open():
        app.run_worker(queues=queues, concurrency=concurrency, install_signal_handlers=True)
