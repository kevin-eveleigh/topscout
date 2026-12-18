"""The fetch agent: its schedule on a fake clock, and whole runs against a Scorito stand-in
(real legacy payloads) uploading through the real /ingest into the test database."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from topscout.agent.runner import Config, run_once
from topscout.agent.schedule import plan
from topscout.agent.state import State
from topscout.agent.upload import Uploader
from topscout.api import ingest as ingest_api
from topscout.api.app import app as api
from topscout.core import alerts, tokens
from topscout.core import models as m
from topscout.ingest.sources import scorito

from conftest import run_parse_jobs
from payloads import ROUND7_MATCHES, body, load

SEASON = scorito.Season()
NOW = datetime(2026, 9, 22, 12, tzinfo=UTC)  # round 7 just played, round 8 on 10-09


def known_state(tmp_path) -> State:
    state = State(tmp_path / "state.json")
    state.learn(load("market_structure"))
    return state


def adapters(due) -> list[str]:
    return [d.request.adapter for d in due]


# --- the schedule -----------------------------------------------------------------------


def test_nothing_but_the_calendar_before_the_calendar_is_known(tmp_path):
    due = plan(State(tmp_path / "s.json"), SEASON, NOW)
    assert adapters(due) == [scorito.MARKET_STRUCTURE]


def test_the_plan_puts_what_matters_now_first(tmp_path):
    due = plan(known_state(tmp_path), SEASON, NOW)
    names = adapters(due)
    assert names[:5] == [
        scorito.MARKET_STRUCTURE, scorito.GAME_PHASES, scorito.TEAMS, scorito.TEAM_PLAYERS,
        scorito.PRICES,
    ]  # fmt: skip
    first_rounds = [d.request.params["market_round_id"] for d in due[5:15]]
    assert first_rounds[:2] == [7347, 7347]  # round 8, the next deadline
    assert 7346 in first_rounds  # round 7, being scored
    # playeravailability answered 404 for every round: not polled since 2026-10-16.
    assert scorito.AVAILABILITY not in names
    # The weekly sweep covers every round, once.
    assert names.count(scorito.ROUND_ENRICHED) == 34 and names.count(scorito.ROUND_MATCHES) == 34
    assert len({d.request.key for d in due}) == len(due)


def test_ttls_and_the_deadline_cadence(tmp_path):
    state = known_state(tmp_path)
    for d in plan(state, SEASON, NOW):
        state.fetched[d.request.key] = NOW.isoformat()
    assert plan(state, SEASON, NOW + timedelta(hours=1)) == []
    later = adapters(plan(state, SEASON, NOW + timedelta(hours=13)))
    assert set(later) == {scorito.MARKET_STRUCTURE, scorito.PRICES}

    # Within 48 h of round 8's deadline, prices every 3 h and the calendar every 2 h.
    near = datetime(2026, 10, 8, 18, tzinfo=UTC)
    for d in plan(state, SEASON, near):
        state.fetched[d.request.key] = near.isoformat()
    soon = adapters(plan(state, SEASON, near + timedelta(hours=3)))
    assert {scorito.MARKET_STRUCTURE, scorito.PRICES} <= set(soon)
    assert scorito.TEAM_PLAYERS not in soon


def test_prices_right_after_a_deadline_then_hourly_for_six_hours(tmp_path):
    """Scorito reprices at a deadline (the winter break, rounds 19-22): the free round
    must not wait 12 h for the next price fetch."""
    state = known_state(tmp_path)
    deadline = next(r.deadline for r in state.rounds if r.deadline and r.deadline > NOW)
    before = deadline - timedelta(minutes=40)  # the final hour's fetch
    state.fetched[scorito.prices(SEASON).key] = before.isoformat()

    def prices_due(at):
        return [d for d in plan(state, SEASON, at) if d.request.adapter == scorito.PRICES]

    assert prices_due(deadline + timedelta(minutes=2)) == []  # not yet: Scorito is busy
    due = prices_due(deadline + timedelta(minutes=5))
    assert [d.why for d in due] == ["prices (just after a deadline)"]
    state.fetched[scorito.prices(SEASON).key] = (deadline + timedelta(minutes=5)).isoformat()
    assert prices_due(deadline + timedelta(minutes=30)) == []
    assert [d.why for d in prices_due(deadline + timedelta(hours=1, minutes=5))] == ["prices"]
    state.fetched[scorito.prices(SEASON).key] = (deadline + timedelta(hours=5)).isoformat()
    # Past the window, back to the slow cadence.
    assert prices_due(deadline + timedelta(hours=7)) == []


def test_results_follow_the_matches(tmp_path):
    state = known_state(tmp_path)
    state.learn(load("round_matches_7346"))
    state.learn(load("matches_7346"))
    due = plan(state, SEASON, NOW)
    overviews = [d for d in due if d.request.adapter == scorito.MATCH_OVERVIEW]
    assert sorted(d.request.params["match_id"] for d in overviews) == ROUND7_MATCHES
    assert scorito.POINTS in adapters(due)

    # After the round is settled: one final fetch each, then never again.
    settled = next(r for r in state.rounds if r.id == 7346).definitive_at + timedelta(hours=3)
    final = [
        d for d in plan(state, SEASON, settled) if d.request.params.get("market_round_id") == 7346
    ]
    assert {d.why for d in final} >= {"final points", "final results", "final lineups"}
    for d in final:
        state.fetched[d.request.key] = settled.isoformat()
    assert not [
        d for d in plan(state, SEASON, settled + timedelta(days=3))
        if d.request.adapter in (scorito.POINTS, scorito.MATCH_OVERVIEW)
        and d.request.params.get("market_round_id") == 7346
    ]  # fmt: skip


def test_a_finished_match_gets_its_lineups_and_points_once_more_after_it(tmp_path):
    """2026-10-10: FOR-TWE's lineups were taken at kickoff + 2 h, still live with every
    player at 0 minutes, and the next fetch was a day away."""
    state = known_state(tmp_path)
    state.learn(load("round_matches_7346"))
    state.learn(load("matches_7346"))  # every match of round 7 played
    match_id = ROUND7_MATCHES[0]
    kickoff, finished = state.kickoff(match_id)
    assert finished
    # Both were last fetched around the final whistle, before Scorito processed it.
    overview = scorito.match_overview(SEASON, 7346, match_id)
    points = scorito.points(SEASON, 7346)
    for key in (overview.key, points.key):
        state.fetched[key] = (kickoff + timedelta(hours=2)).isoformat()

    def due_at(at):
        return {d.request.key: d.why for d in plan(state, SEASON, at)}

    assert overview.key not in due_at(kickoff + timedelta(hours=2, minutes=30))
    after = due_at(kickoff + timedelta(hours=3))
    assert after[overview.key] == "lineups (after the match)"
    assert after[points.key] == "points (after the match)"
    state.fetched[overview.key] = (kickoff + timedelta(hours=3)).isoformat()
    assert overview.key not in due_at(kickoff + timedelta(hours=6))  # then daily again


def overview(match_id: int, *, lineups: bool, at: datetime):
    """A pre-kickoff overview of a round-7 match, with or without the lineups."""
    data = json.loads(body("match_overview_64445"))
    data["Content"].update(Id=match_id, MatchStatus=0, MatchEvents=[])
    for side in ("HomeTeamLineup", "AwayTeamLineup"):
        if not lineups:
            data["Content"][side]["Lineup"] = data["Content"][side]["Substitutes"] = []
    fetched = load("match_overview_64445", fetched_at=at, content=json.dumps(data).encode())
    return replace(fetched, params={**fetched.params, "match_id": match_id})


def test_every_match_s_lineups_are_polled_each_run_from_an_hour_before_until_they_are_out(
    tmp_path,
):
    """Scorito had the lineups 40-48 minutes ahead in rounds 8-9; the captain alert needs
    them for every match, not only the deadline's."""
    state = known_state(tmp_path)
    state.learn(load("round_matches_7346"))
    state.learn(load("matches_7346"))
    # 64445 and 64627 kick off together on Sunday 2026-09-20 12:30 UTC, long after the
    # deadline (Friday 18:00): round 7 is the round being played.
    kickoff = datetime(2026, 9, 20, 12, 30, tzinfo=UTC)
    out_at = kickoff - timedelta(minutes=45)  # 64445's lineups appear; 64627's never do
    polled: dict[int, list[int]] = {64445: [], 64627: []}
    tick = kickoff - timedelta(minutes=75)
    while tick <= kickoff + timedelta(minutes=10):  # launchd: a run every 5 minutes
        fetch_at = tick + timedelta(seconds=20)  # a few requests into the run
        for d in plan(state, SEASON, tick):
            match_id = d.request.params.get("match_id")
            if d.request.adapter != scorito.MATCH_OVERVIEW or match_id not in polled:
                continue
            assert d.why == "lineups (before kickoff)"
            polled[match_id].append(int((kickoff - tick).total_seconds() // 60))
            state.fetched[d.request.key] = fetch_at.isoformat()
            state.learn(overview(match_id, lineups=match_id == 64445 and tick >= out_at,
                                 at=fetch_at))  # fmt: skip
        tick += timedelta(minutes=5)
    assert polled[64445] == [60, 55, 50, 45]  # stops once they are stored
    assert polled[64627] == list(range(60, 0, -5))  # every run until kickoff, then not
    state.save()
    assert State.load(state.path).lineups == {64445}

    # The deadline's own match is still covered while its round is the next one.
    deadline = next(r for r in state.rounds if r.id == 7346).deadline
    fresh = known_state(tmp_path / "fresh")
    fresh.learn(load("round_matches_7346"))
    fresh.learn(load("matches_7346"))
    first = [
        d.request.params["match_id"]
        for d in plan(fresh, SEASON, deadline - timedelta(minutes=30))
        if d.why == "lineups (before kickoff)"
    ]
    assert first == [64717]


# --- whole runs ---------------------------------------------------------------------------


def scorito_standin(
    requests_seen: list[str], *, block: bool | set[str] = False, missing: str | None = None
):
    """Serves the legacy payloads; `block` blocks every host (True) or the given ones, and
    paths matching `missing` answer 404."""
    routes = [
        (r"/marketstructure/312$", "market_structure"),
        (r"/gamePhase/312$", "game_phases"),
        (r"/marketroundenriched/7346$", "round_enriched_7346"),
        (r"/marketroundenriched/7350$", "round_enriched_7350"),
        (r"/teams/event/806$", "teams"),
        (r"/teamplayer/event/806$", "team_players"),
        (r"/teamplayerenriched/market/312$", "prices_0903"),
        (r"/marketroundmatch/7346$", "round_matches_7346"),
        (r"/matches$", "matches_7346"),
        (r"/matchplayerpoints/marketround/7346$", "points_7346"),
        (r"/playeravailability/312/7347$", "availability_7343"),
        *((rf"/matchoverview/{mid}$", f"match_overview_{mid}") for mid in ROUND7_MATCHES),
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        requests_seen.append(str(request.url))
        if block is True or (block and request.url.host in block):
            return httpx.Response(403, text="<html>Just a moment...</html>",
                                  headers={"content-type": "text/html"})  # fmt: skip
        for pattern, name in routes:
            if missing and re.search(missing, request.url.path):
                break
            if re.search(pattern, request.url.path):
                return httpx.Response(
                    200, content=body(name), headers={"content-type": "application/json"}
                )
        return httpx.Response(404, json={"error": "not found"})

    return httpx.Client(transport=httpx.MockTransport(handler))


@pytest.fixture
def token(session):
    ingest_api.reset_limits()
    value = tokens.create(session, "laptop", ["scorito."])
    session.commit()
    return value


def config(tmp_path, **kw) -> Config:
    kw.setdefault("delay", (0, 0))
    return Config(server="http://testserver", state_dir=tmp_path, **kw)


def uploader(tmp_path, token, http=None) -> Uploader:
    return Uploader(
        "http://testserver",
        token,
        tmp_path / "spool",
        http=http or TestClient(api),
        sleep=lambda s: None,
    )


def test_a_run_uploads_through_ingest_and_the_worker_parses_it(tmp_path, token, session):
    seen: list[str] = []
    summary = run_once(
        config(tmp_path, max_requests=200),
        token=token,
        scorito_http=scorito_standin(seen),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    assert summary.stopped is None, summary
    # Structure, phases, teams, players, prices, 2 enriched, 1 round-match list, the round's
    # matches, 9 overviews and its points: everything the stand-in serves but availability.
    assert summary.fetched == 19 and summary.uploaded == {"stored": 19}
    assert len(seen) == len(set(seen))  # nothing asked twice in a run

    assert run_parse_jobs(session) == 19
    raws = session.scalars(select(m.RawPayload)).all()
    assert len(raws) == 19 and all(r.fetched_by == "agent:laptop" for r in raws)
    assert all(r.parsed_at and r.parse_error is None for r in raws), [
        (r.source, r.parse_error) for r in raws if r.parse_error
    ]
    assert session.scalar(select(func.count()).select_from(m.Round)) == 34
    assert session.scalar(select(func.count()).select_from(m.Appearance)) > 300

    # The next run a minute later has nothing to do.
    again = run_once(
        config(tmp_path),
        token=token,
        scorito_http=scorito_standin(seen := []),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW + timedelta(minutes=1),
        sleep=lambda s: None,
    )
    assert again.fetched == 0 and seen == []


def test_a_bot_challenge_backs_off(tmp_path, token):
    seen: list[str] = []
    summary = run_once(
        config(tmp_path),
        token=token,
        scorito_http=scorito_standin(seen, block=True),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    assert summary.stopped.startswith("blocked") and len(seen) == 1
    state = State.load(tmp_path / "state.json")
    assert state.blocked == {"platform.scorito.com": NOW + timedelta(hours=6)}
    later = run_once(
        config(tmp_path),
        token=token,
        scorito_http=scorito_standin(seen),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW + timedelta(hours=1),
        sleep=lambda s: None,
    )
    assert later.stopped.startswith("backing off") and len(seen) == 1


def test_a_block_alerts_the_owner_and_the_next_payload_from_that_host_resolves_it(
    tmp_path, token, session
):
    """2026-10-13 on: Cloudflare blocked football.scorito.com for days and nobody heard,
    since the round deadlines from another host kept every check green."""
    run_once(
        config(tmp_path),
        token=token,
        scorito_http=scorito_standin([], block=True),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    session.commit()
    [alert] = alerts.open_alerts(session, "agent_blocked")
    host = scorito.PLATFORM.removeprefix("https://")  # the first request: the calendar
    assert (alert.key, alert.severity) == (host, "critical")
    assert "laptop agent" in alert.summary and host in alert.summary
    assert alert.details["until"] == (NOW + timedelta(hours=6)).isoformat()
    assert "403" in alert.details["error"]

    run_once(
        config(tmp_path),
        token=token,
        scorito_http=scorito_standin([]),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW + timedelta(hours=7),
        sleep=lambda s: None,
    )
    session.commit()
    assert alerts.open_alerts(session, "agent_blocked") == []


def test_a_block_on_one_host_leaves_the_others_fetching(tmp_path, token, session):
    """2026-10-13 on: football.scorito.com blocked us, and one global backoff also kept
    the prices and points (footballmanager-query.scorito.com) away for days."""
    seen: list[str] = []
    football = scorito.FOOTBALL.removeprefix("https://")
    summary = run_once(
        config(tmp_path, max_requests=200),
        token=token,
        scorito_http=scorito_standin(seen, block={football}),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    state = State.load(tmp_path / "state.json")
    assert state.blocked == {football: NOW + timedelta(hours=6)}
    assert sum(football in u for u in seen) == 1  # asked once, then left alone
    got = {r.source for r in session.scalars(select(m.RawPayload))}
    assert {"scorito.market_structure", "scorito.prices", "scorito.points"} <= got
    assert not any(s in got for s in ("scorito.teams", "scorito.team_players"))
    assert summary.stopped.startswith("blocked")

    # An hour on, the other hosts are polled as their TTLs say; football stays alone.
    later: list[str] = []
    run_once(
        config(tmp_path, max_requests=200),
        token=token,
        scorito_http=scorito_standin(later, block={football}),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW + timedelta(hours=1),
        sleep=lambda s: None,
    )
    assert not any(football in u for u in later)


def test_the_old_global_backoff_carries_over_to_its_host(tmp_path):
    (tmp_path / "state.json").write_text(json.dumps({
        "blocked_until": "2026-10-16T12:08:56+00:00",
        "last_error": "scorito.teams: HTTP 403 challenge from football.scorito.com",
    }))  # fmt: skip
    state = State.load(tmp_path / "state.json")
    assert state.blocked == {"football.scorito.com": datetime(2026, 10, 16, 12, 8, 56, tzinfo=UTC)}
    state.save()
    assert "blocked_until" not in json.loads((tmp_path / "state.json").read_text())


def test_a_failed_block_report_never_stops_the_backoff(tmp_path, token):
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    summary = run_once(
        config(tmp_path),
        token=token,
        scorito_http=scorito_standin([], block=True),
        uploader=uploader(tmp_path, token, http=down),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    assert summary.stopped.startswith("blocked")
    assert State.load(tmp_path / "state.json").blocked == {
        "platform.scorito.com": NOW + timedelta(hours=6)
    }


def test_a_server_outage_spools_and_nothing_is_fetched_twice(tmp_path, token, session):
    down = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    seen: list[str] = []
    first = run_once(
        config(tmp_path, max_requests=3),
        token=token,
        scorito_http=scorito_standin(seen),
        uploader=uploader(tmp_path, token, http=down),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    assert first.uploaded == {"spooled": 3} and len(list((tmp_path / "spool").iterdir())) == 3

    # Back up: the spool goes first, and those three are not fetched from Scorito again.
    fetched_before = list(seen)
    second = run_once(
        config(tmp_path, max_requests=2),
        token=token,
        scorito_http=scorito_standin(seen),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW + timedelta(minutes=30),
        sleep=lambda s: None,
    )
    assert second.spool_sent == 3 and not list((tmp_path / "spool").iterdir())
    assert not set(seen[len(fetched_before) :]) & set(fetched_before)
    assert session.scalar(select(func.count()).select_from(m.RawPayload)) == 5


def test_a_refused_token_stops_the_run(tmp_path, session):
    seen: list[str] = []
    summary = run_once(
        config(tmp_path),
        token="tsi_revoked",
        scorito_http=scorito_standin(seen),
        uploader=uploader(tmp_path, "tsi_revoked"),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    assert summary.stopped.startswith("the server refused the token") and len(seen) == 1
    assert "auth" in State.load(tmp_path / "state.json").last_error


def test_a_backfill_fetches_a_finished_season_once(tmp_path):
    from topscout.agent.schedule import backfill_plan
    from topscout.ingest.sources.scorito import RoundInfo

    old = scorito.Season(271, 711)
    state = State(tmp_path / "b.json")
    first = backfill_plan(state, old, NOW)
    assert [d.request.adapter for d in first] == [scorito.MARKET_STRUCTURE]
    state.rounds = [RoundInfo(6155, 1, NOW, None, None), RoundInfo(6156, 2, NOW, None, None)]
    state.round_matches = {6155: [1, 2]}
    due = backfill_plan(state, old, NOW)
    kinds = [d.request.adapter for d in due]
    assert kinds.count(scorito.MATCH_OVERVIEW) == 2 and kinds.count(scorito.POINTS) == 1
    assert scorito.AVAILABILITY not in kinds and all(d.ttl is None for d in due)
    for d in due:
        state.fetched[d.request.key] = NOW.isoformat()
    state.round_matches[6156] = [3]
    rest = backfill_plan(state, old, NOW)
    assert {d.request.adapter for d in rest} == {
        scorito.MATCHES,
        scorito.MATCH_OVERVIEW,
        scorito.POINTS,
    }


def test_a_404_is_logged_counted_and_waits_its_turn_like_any_request(tmp_path, token, caplog):
    """Until 2026-10-16 a 404 left no log line, skipped the wait before the next request
    and didn't count toward the cap (playeravailability: ~37 a round, all unseen)."""
    sleeps: list[float] = []
    caplog.set_level("INFO", logger="topscout.agent.runner")
    summary = run_once(
        config(tmp_path, max_requests=200, delay=(2.0, 2.0)),
        token=token,
        scorito_http=scorito_standin([], missing=r"/matchplayerpoints/"),
        uploader=uploader(tmp_path, token),
        clock=lambda: NOW,
        sleep=sleeps.append,
    )
    # The stand-in serves round 7 only, so other rounds answer 404 too.
    assert summary.not_found >= 1 and summary.asked == summary.fetched + summary.not_found
    assert sleeps.count(2.0) == summary.asked - 1  # a wait before every request but the first
    assert any("scorito.points" in r.message and "404" in r.message for r in caplog.records)

    capped = run_once(
        config(tmp_path / "capped", max_requests=3),
        token=token,
        scorito_http=scorito_standin([], block=True),
        uploader=uploader(tmp_path / "capped", token),
        clock=lambda: NOW,
        sleep=lambda s: None,
    )
    assert capped.asked <= 3


def test_the_football_endpoints_use_scoritos_new_host():
    """2026-10-16: football.scorito.com/footballGeneric/v2.0 became
    sports-football.scorito.com/v1 (same JSON); the old host blocks everyone."""
    urls = [
        scorito.teams(SEASON).url,
        scorito.team_players(SEASON).url,
        scorito.matches(SEASON, 7347, [64720, 64569]).url,
        scorito.match_overview(SEASON, 7347, 64720).url,
    ]
    assert urls == [
        "https://sports-football.scorito.com/v1/teams/event/806",
        "https://sports-football.scorito.com/v1/teamplayer/event/806",
        "https://sports-football.scorito.com/v1/matches?matchIds=64569&matchIds=64720",
        "https://sports-football.scorito.com/v1/matchoverview/64720",
    ]
    assert "sports-football.scorito.com" in scorito.HOSTS
    assert "football.scorito.com" in scorito.HOSTS  # stored payloads stay valid
