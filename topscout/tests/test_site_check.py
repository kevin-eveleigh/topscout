"""The public-site watchdog: a dead proxy opens a critical owner alert, once it fails
twice in a row, and resolves itself when the site answers again."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from topscout.core import alerts
from topscout.core.db import session_scope
from topscout.worker import tasks

NOW = datetime(2026, 9, 25, 2, 5, tzinfo=UTC)


class Fake:
    def __init__(self, outcome):
        self.outcome = outcome

    def get(self, url, timeout):
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return httpx.Response(self.outcome, request=httpx.Request("GET", url))


def open_site_alerts():
    with session_scope() as s:
        return [(a.severity, a.summary) for a in alerts.open_alerts(s, "site_down")]


def test_two_failures_alert_and_a_success_resolves(session):
    session.commit()
    tasks._site_failures = 0
    down = Fake(httpx.ConnectError("refused"))
    assert tasks.check_site(NOW, down) is False
    assert open_site_alerts() == []  # one failure could be a blip
    assert tasks.check_site(NOW, down) is False
    [(severity, summary)] = open_site_alerts()
    assert severity == "critical" and "ConnectError" in summary
    assert tasks.check_site(NOW, Fake(200)) is True
    assert open_site_alerts() == []


def test_a_server_error_counts_as_down(session):
    session.commit()
    tasks._site_failures = 0
    tasks.check_site(NOW, Fake(502))
    tasks.check_site(NOW, Fake(502))
    assert "HTTP 502" in open_site_alerts()[0][1]
