from __future__ import annotations

from fastapi.testclient import TestClient

from topscout.api.app import app as api


def test_home_serves_the_landing_page():
    res = TestClient(api).get("/")
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/html")
    assert "<title>TopScout</title>" in res.text
