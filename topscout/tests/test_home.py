"""The web app served by the API: the SPA with its caching rules, API paths never
swallowed by the fallback, the placeholder page without a build, and a generated client
that matches the API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from topscout.api import web
from topscout.api.app import app as api


@pytest.fixture
def dist(tmp_path, monkeypatch):
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>TopScout</title><div id=root>")
    (tmp_path / "assets" / "index-abc123.js").write_text("console.log(1)")
    (tmp_path / "sw.js").write_text("// sw")
    monkeypatch.setattr(web, "web_dir", lambda: tmp_path)
    return tmp_path


def test_without_a_build_the_placeholder_answers(monkeypatch):
    monkeypatch.setattr(web, "web_dir", lambda: None)
    res = TestClient(api).get("/")
    assert res.status_code == 200 and "<title>TopScout</title>" in res.text


def test_the_spa_and_its_caching(dist):
    client = TestClient(api)
    home = client.get("/")
    assert home.status_code == 200 and "id=root" in home.text
    assert home.headers["cache-control"] == "no-cache"
    for route in ("/instellingen", "/login/verify", "/join/abc", "/sync"):
        res = client.get(route)
        assert res.status_code == 200 and "id=root" in res.text, route
    asset = client.get("/assets/index-abc123.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    assert client.get("/sw.js").headers["cache-control"] == "no-cache"
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/icon-999.png").status_code == 404


def test_a_static_site_inside_the_web_root(dist):
    site = dist / "docs" / "behind-the-scenes"
    site.mkdir(parents=True)
    (site / "index.html").write_text("<title>Behind the scenes</title>")
    (site / "solver.html").write_text("<title>Solver</title>")
    client = TestClient(api)
    res = client.get("/docs/behind-the-scenes", follow_redirects=False)
    assert res.status_code == 308 and res.headers["location"] == "/docs/behind-the-scenes/"
    index = client.get("/docs/behind-the-scenes/")
    assert index.status_code == 200 and "Behind the scenes" in index.text
    assert index.headers["cache-control"] == "no-cache"
    assert "Solver" in client.get("/docs/behind-the-scenes/solver.html").text
    assert client.get("/docs/behind-the-scenes/missing.html").status_code == 404
    assert "id=root" in client.get("/docs/").text  # no index there: the app, as before


def test_api_paths_never_fall_back_to_the_app(dist):
    client = TestClient(api)
    res = client.get("/api/nope")
    assert res.status_code == 404 and res.headers["content-type"].startswith("application/json")
    assert client.get("/healthz").headers["content-type"].startswith("application/json")
    assert client.get("/%2e%2e/%2e%2e/etc/passwd").status_code in (200, 404)
    assert "root:" not in client.get("/../../etc/passwd").text


def test_the_web_clients_openapi_spec_is_current():
    """web/openapi.json generates the TypeScript client; regenerate it when the API
    changes: `uv run topscout openapi --out web/openapi.json && (cd web && npm run api-types)`."""
    committed = Path(__file__).resolve().parents[2] / "web" / "openapi.json"
    assert json.loads(committed.read_text()) == json.loads(json.dumps(api.openapi()))
