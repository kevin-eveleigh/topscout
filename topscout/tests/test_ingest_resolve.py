"""One resolver from a source's club, player and match names to ours, and the guard that
tells the owner when a club playing now has no name in a source's list."""

from __future__ import annotations

from datetime import timedelta

from topscout.core import alerts
from topscout.ingest import resolve

import projection_world as pw

# Real short names for the test world's six clubs, so the sources' lists apply.
REAL = ["FEY", "AZ", "PSV", "AJA", "TWE", "UTR"]


def world(session):
    w = pw.build(session, played_rounds=4)
    for club, code in zip(w.clubs, REAL, strict=True):
        club.short_name = code
    w.clubs[4].name, w.clubs[4].aliases = "FC Twente", ["Tukkers"]
    session.flush()
    return w


def test_each_source_names_our_clubs_its_own_way(session):
    w = world(session)
    twente = w.clubs[4].id
    sportsgambler, odds, plain = (
        resolve.Clubs(session, s) for s in ("sportsgambler", "odds", None)
    )
    assert sportsgambler.id("twente") == odds.id("FC Twente Enschede") == twente
    assert plain.id("TWE") == plain.id("FC Twente") == plain.id("Twente") == twente  # FC dropped
    assert plain.id("tukkers") == twente  # the club's aliases
    assert plain.code("twe") == twente and plain.code("Twente") is None  # short names only
    assert plain.id("twente enschede") is None and plain.id(None) is None


def test_a_fixture_by_its_clubs_in_a_season_or_near_a_time(session):
    w = world(session)
    f = w.fixtures[6][0]
    h, a = f.home_club_id, f.away_club_id
    assert resolve.fixture(session, h, a, season_id=w.season.id) == f  # the pair meets once
    assert resolve.fixture(session, h, a, at=f.kickoff_at + timedelta(days=3)) == f
    assert resolve.fixture(session, h, a, at=f.kickoff_at + timedelta(days=5)) is None
    assert resolve.fixture(session, None, a, season_id=w.season.id) is None


def test_a_club_missing_from_a_source_alerts_the_owner_until_it_is_added(session, monkeypatch):
    w = world(session)
    now = pw.deadline(5)
    assert resolve.check(session, now) == {}
    assert alerts.open_alerts(session, "club_names") == []

    w.clubs[2].short_name = "DOR"  # a promoted club none of the lists know yet
    session.flush()
    missing = resolve.check(session, now)
    assert missing == {s: ["DOR"] for s in ("sportsgambler", "odds", "fotmob", "fcupdate")}
    by_source = {a.key: a for a in alerts.open_alerts(session, "club_names")}
    assert set(by_source) == set(missing) and "DOR" in by_source["odds"].summary

    monkeypatch.setitem(resolve.LISTS, "odds", resolve.LISTS["odds"] | {"DOR"})
    resolve.check(session, now)
    assert {a.key for a in alerts.open_alerts(session, "club_names")} == {
        "sportsgambler",
        "fotmob",
        "fcupdate",
    }


def test_clubs_that_stopped_playing_are_not_checked(session):
    w = world(session)
    w.clubs[2].short_name = "DOR"
    session.flush()
    after_the_season = max(f.kickoff_at for fs in w.fixtures.values() for f in fs)
    assert resolve.check(session, after_the_season + resolve.PLAYING + timedelta(days=1)) == {}
