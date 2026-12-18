"""FotMob's expected goals (ideas 8 and 9) on real payloads: the match and season pages,
fixture and player matching, and the box's FotMob planner."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from topscout.core import models as m
from topscout.ingest import service
from topscout.ingest.parsers.base import ParseError
from topscout.ingest.parsers.fotmob import FotmobLeague, FotmobMatch, Matcher, league_matches
from topscout.ingest.resolve import normalize
from topscout.ingest.sources import web
from topscout.worker import tasks

from payloads import SCORITO_ROUND7, body, ingest, load

AZ_TEL = 5781752  # round 7 of 2026-27: Scorito match 64445


def test_a_match_reads_team_and_player_xg():
    parsed = FotmobMatch().parse(body("fotmob_match_5781752"), {"match_id": AZ_TEL})
    assert parsed["match_id"] == AZ_TEL and parsed["finished"]
    assert parsed["xg"] == [Decimal("2.61"), Decimal("0.11")]
    played = [p for p in parsed["players"] if p["minutes"] > 0]
    assert 26 <= len(played) <= 32
    assert sum(p["xg"] for p in played if p["team"] == parsed["home"]) > Decimal("2")
    assert all(p["xa"] >= 0 and p["full_name"] for p in played)


def test_the_season_page_lists_finished_matches():
    matches = league_matches(body("fotmob_league_2026"))
    assert len(matches) == 306
    az = next(x for x in matches if x["match_id"] == AZ_TEL)
    assert az["finished"] and az["kickoff"].tzinfo is not None
    assert any(not x["finished"] for x in matches)


def test_the_public_pages_read_like_the_api():
    """Since 2026-12-01 the API answers 403 (Turnstile); the pages embed the same JSON."""
    api = FotmobMatch().parse(body("fotmob_match_5781752"), {"match_id": AZ_TEL})
    page = FotmobMatch().parse(body("fotmob_match_page_5781752"), {"match_id": AZ_TEL})
    assert page["match_id"] == AZ_TEL and page["finished"]
    for key in ("home", "away", "kickoff", "xg"):
        assert page[key] == api[key], key
    ids = {p["fotmob_player_id"] for p in page["players"] if p["minutes"] > 0}
    assert ids == {p["fotmob_player_id"] for p in api["players"] if p["minutes"] > 0}

    season = FotmobLeague().parse(body("fotmob_league_page_2026"), {})
    assert len(season) == 306
    az = next(x for x in season if x["match_id"] == AZ_TEL)
    assert az["finished"] and az["kickoff"] == api["kickoff"]


def test_a_page_without_its_data_is_a_parse_error():
    with pytest.raises(ParseError, match="__NEXT_DATA__"):
        FotmobMatch().parse(b"<!DOCTYPE html><html><body>Just a moment</body></html>", {})


def test_a_match_lands_on_its_fixture_and_players(session):
    ingest(session, *SCORITO_ROUND7)
    report = ingest(session, "fotmob_match_5781752")["fotmob_match_5781752"]
    fixture = session.scalar(select(m.Fixture).where(m.Fixture.scorito_match_id == 64445))
    xg = session.scalar(select(m.FixtureXg))
    assert xg.fixture_id == fixture.id and xg.fotmob_match_id == AZ_TEL
    assert (xg.home_xg, xg.away_xg) == (Decimal("2.61"), Decimal("0.11"))
    assert xg.provenance == "fotmob" and xg.parser_version == "fotmob.match@2"
    counts = report.counts
    assert counts["matched"] == counts["players"]  # every player who played
    # Each matched player played for that club in that fixture, by Scorito's account.
    rows = session.execute(
        select(m.AppearanceXg.player_id, m.AppearanceXg.club_id, m.Appearance.club_id)
        .outerjoin(m.Appearance, (m.Appearance.fixture_id == m.AppearanceXg.fixture_id)
                   & (m.Appearance.player_id == m.AppearanceXg.player_id))
        .where(m.AppearanceXg.player_id.is_not(None), m.AppearanceXg.minutes > 0)
    ).all()  # fmt: skip
    assert rows and all(ours == scorito for _, ours, scorito in rows)
    # A reparse rebuilds the same rows.
    before = session.scalar(select(func.count()).select_from(m.AppearanceXg))
    service.reparse(session, web.FOTMOB_MATCH)
    assert session.scalar(select(func.count()).select_from(m.AppearanceXg)) == before


def test_a_match_without_its_fixture_waits(session):
    ingest(session, "market_structure", "teams")
    report = ingest(session, "fotmob_match_5781752")["fotmob_match_5781752"]
    assert report.pending["fixture"] == 1
    assert session.scalar(select(func.count()).select_from(m.FixtureXg)) == 0


def test_names_fold_and_spellings_pair_within_the_club():
    assert normalize("Stefán Sigurðarson") == "stefan sigurdarson"
    matcher = Matcher.__new__(Matcher)
    matcher.minutes = {
        1: (10, 27, "Thomas Verheydt"), 2: (10, 90, "Weslley Patati"),
        3: (20, 27, "Thomas Verheydt"), 4: (10, 90, "Rick Meissen"),
    }  # fmt: skip
    rows = [
        {"name": "Thomas Verheijdt", "club_id": 10, "minutes": 27, "player_id": None},
        {"name": "Weslley Pinto", "club_id": 10, "minutes": 88, "player_id": None},
        {"name": "Rick Meissen", "club_id": 10, "minutes": 90, "player_id": 4},
        {"name": "Somebody Else", "club_id": 10, "minutes": 3, "player_id": None},
    ]
    matcher.pair_leftovers(rows)
    assert [r["player_id"] for r in rows] == [1, 2, 4, None]


def test_the_planner_fetches_lists_then_finished_matches_twice(session):
    ingest(session, "market_structure")  # the 2026-27 season
    listed_at = datetime(2026, 10, 10, 13, tzinfo=UTC)
    due = tasks.fotmob_due(session, listed_at)
    assert [r.adapter for r in due] == [web.FOTMOB_LEAGUE]
    assert due[0].params == {"id": 57, "season": "2026/2027"}
    assert "/api/" not in due[0].url  # the public page (robots.txt disallows /api/*)

    service.store(session, load("fotmob_league_2026", fetched_at=listed_at), "test")
    due = tasks.fotmob_due(session, listed_at + timedelta(hours=1))
    assert all(r.adapter == web.FOTMOB_MATCH for r in due)  # the list is fresh
    assert len(due) == tasks.FOTMOB_PER_RUN  # a backfill trickles in, newest first
    kickoffs = {x["match_id"]: x["kickoff"] for x in league_matches(body("fotmob_league_2026"))}
    got = [kickoffs[r.params["match_id"]] for r in due]
    assert got == sorted(got, reverse=True)
    assert tasks.fotmob_due(session, listed_at + timedelta(hours=6))[0].adapter == web.FOTMOB_LEAGUE

    def due_for_az(at: datetime) -> bool:
        return any(r.params.get("match_id") == AZ_TEL for r in tasks.fotmob_due(session, at))

    kickoff = kickoffs[AZ_TEL]
    # Fetched 3 hours after kickoff, once more 2 days after, then never.
    service.store(session, load("fotmob_match_5781752", fetched_at=kickoff + timedelta(hours=3)),
                  "test")  # fmt: skip
    session.flush()
    assert not due_for_az(kickoff + timedelta(days=1))
    assert due_for_az(kickoff + timedelta(days=2, minutes=1))
    again = load("fotmob_match_5781752", content=body("fotmob_match_5781752") + b" ",
                 fetched_at=kickoff + timedelta(days=2, minutes=5))  # fmt: skip
    service.store(session, again, "test")
    session.flush()
    assert not due_for_az(kickoff + timedelta(days=30))


def test_the_planner_counts_api_and_page_payloads_alike(session):
    """A list or match fetched from the API (up to 2026-12-10) isn't fetched again as a
    page, and the page list names the matches as the API's did."""
    ingest(session, "market_structure")
    listed_at = datetime(2026, 12, 18, 10, 46, tzinfo=UTC)
    service.store(session, load("fotmob_league_page_2026", fetched_at=listed_at), "test")
    session.flush()
    due = tasks.fotmob_due(session, listed_at + timedelta(hours=1))
    assert due and all(r.adapter == web.FOTMOB_MATCH for r in due)
    assert all(r.url.startswith("https://www.fotmob.com/match/") for r in due)
    kickoff = next(x["kickoff"] for x in league_matches(body("fotmob_league_page_2026"))
                   if x["match_id"] == AZ_TEL)  # fmt: skip
    api = load("fotmob_match_5781752", fetched_at=kickoff + timedelta(hours=3))
    again = load("fotmob_match_5781752", content=body("fotmob_match_5781752") + b" ",
                 fetched_at=kickoff + timedelta(days=2, minutes=5))  # fmt: skip
    for fetched in (api, again):
        service.store(session, fetched, "test")
    session.flush()
    later = tasks.fotmob_due(session, listed_at + timedelta(hours=2))
    assert AZ_TEL not in {r.params["match_id"] for r in later}
