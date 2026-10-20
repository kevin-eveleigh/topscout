"""The HTTP API: the health endpoint the deploy and Docker rely on (D5), the agent's
`/ingest` (slice 3), the owner-only admin pages, the co-coach API and the web app (slice 5)."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Response
from sqlalchemy import text

from topscout.api import admin, admin_news, auth, coach, ingest, telegram, web
from topscout.core.db import engine
from topscout.settings import settings

app = FastAPI(title="TopScout", version="0.1.0", docs_url=None, redoc_url=None)
app.include_router(ingest.router)
app.include_router(auth.router)
app.include_router(coach.router)
app.include_router(telegram.router)
app.include_router(admin.router)
app.include_router(admin_news.router)

# Oldest waiting job per queue: waiting since it was deferred, or since its scheduled time.
QUEUE_LAG = text(
    """
    SELECT j.queue_name,
           EXTRACT(EPOCH FROM max(now() - greatest(e.at, coalesce(j.scheduled_at, e.at)))) AS wait_s
    FROM procrastinate_jobs j
    JOIN procrastinate_events e ON e.job_id = j.id AND e.type = 'deferred'
    WHERE j.status = 'todo' AND coalesce(j.scheduled_at, e.at) <= now()
    GROUP BY j.queue_name
    """
)
LAST_HEARTBEAT = text(
    """
    SELECT EXTRACT(EPOCH FROM now() - max(e.at))
    FROM procrastinate_events e JOIN procrastinate_jobs j ON j.id = e.job_id
    WHERE j.task_name = 'heartbeat' AND e.type = 'succeeded'
    """
)


def health() -> tuple[bool, dict[str, Any]]:
    """Healthy when the database answers and no queue has a job waiting too long.

    The heartbeat age is reported, not judged: the external dead-man switch (healthchecks.io)
    owns that alarm, and a stale worker must not make the API's deploy roll back.
    """
    checks: dict[str, Any] = {}
    try:
        with engine().connect() as conn:
            conn.execute(text("SELECT 1"))
            checks["db"] = "ok"
            lag = {row.queue_name: round(float(row.wait_s), 1) for row in conn.execute(QUEUE_LAG)}
            beat = conn.execute(LAST_HEARTBEAT).scalar()
    except Exception as exc:  # the endpoint must answer, whatever broke
        return False, {"db": f"error: {type(exc).__name__}"}
    limit = settings().queue_lag_max_s
    checks["queues"] = {q: {"oldest_wait_s": s, "ok": s <= limit} for q, s in sorted(lag.items())}
    checks["heartbeat_age_s"] = None if beat is None else round(float(beat), 1)
    return all(q["ok"] for q in checks["queues"].values()), checks


@app.get("/healthz")
def healthz(response: Response) -> dict[str, Any]:
    ok, checks = health()
    response.status_code = 200 if ok else 503
    return {"status": "ok" if ok else "degraded", "checks": checks}


# Last: the web app's catch-all must not shadow any route above.
app.include_router(web.router)
