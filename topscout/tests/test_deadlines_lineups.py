"""Moving deadlines, late matches and lineups (owner's review, 2026-09-23): sportsgambler
on real pages, Scorito deadline moves and pre-match lineups, the agent's deadline-hour
cadence and stragglers, and the box's sportsgambler planner."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from topscout.agent.schedule import plan
from topscout.agent.state import State
from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest import service
from topscout.ingest.parsers.lineups import SportsgamblerLineup, cards, rematch
from topscout.ingest.sources import scorito
from topscout.worker import tasks

from payloads import SCORITO_ROUND7, body, ingest, load

SEASON = scorito.Season()
LISTED = datetime(2026, 9, 23, 17, 20, tzinfo=UTC)
R8_DEADLINE = datetime(2026, 10, 9, 18, tzinfo=UTC)


def count(session, model, *where) -> int:
    return session.scalar(select(func.count()).select_from(model).where(*where))


def store(session, name: str, content: bytes | None = None, at: datetime | None = None):
    stored = service.store(session, load(name, content=content, fetched_at=at), "test")
    return service.parse(session, stored.raw_payload_id)


# --- sportsgambler pages ----------------------------------------------------------------------


def test_the_list_reads_kickoffs_weeks_ahead():
    found = cards(body("sportsgambler_list"))
    psv = next(c for c in found if c.home == "PSV" and c.away == "SC Heerenveen")
    assert psv.kickoff(LISTED) == R8_DEADLINE  # 20:00 in Amsterdam, round 8's deadline
    assert psv.status == "predicted" and psv.sportsgambler_id == 5781762
    later = [c for c in found if c.kickoff(LISTED) > datetime(2026, 10, 12, tzinfo=UTC)]
    assert later and all(c.status is None for c in later)  # kickoffs before any lineup
    assert any(c.status == "confirmed" for c in found)


def test_match_pages_read_the_xi_and_the_bench():
    predicted = SportsgamblerLineup().parse(body("sportsgambler_detail_predicted"), {})
    assert predicted.kind == "predicted" and predicted.formations == ("4-2-3-1", "4-2-3-1")
    assert [s.role for s in predicted.slots].count("starting") == 22
    assert "Ricardo Pepi" in {s.name for s in predicted.slots}
    confirmed = SportsgamblerLineup().parse(body("sportsgambler_detail_confirmed"), {})
    assert confirmed.kind == "confirmed" and confirmed.formations == ("3-4-3", "4-2-3-1")
    bench = [s for s in confirmed.slots if s.role == "bench"]
    assert len(bench) == 24 and bench[0].shirt == 8 and bench[0].name == "Isak Hansen-Aaroeen"


def test_a_confirmed_lineup_is_stored_once_and_matched(session):
    ingest(session, *SCORITO_ROUND7)
    report = store(session, "sportsgambler_detail_confirmed")
    assert report.counts["new"] == 1
    lineup = session.scalar(select(m.Lineup))
    fixture = session.get(m.Fixture, lineup.fixture_id)
    assert fixture.scorito_match_id in {
        f.scorito_match_id for f in session.scalars(select(m.Fixture))
    } and (lineup.source, lineup.kind) == ("sportsgambler", "confirmed")
    rows = session.scalars(
        select(m.LineupPlayer).where(m.LineupPlayer.lineup_id == lineup.id)
    ).all()
    assert len(rows) == 46
    starters = [r for r in rows if r.role == "starting"]
    assert sum(r.player_id is not None for r in starters) >= 18

    # The bench's "Isak Hansen-Aaroeen" is the market's Hansen-Aaröen (2026-11).
    isak = next(r for r in rows if r.name == "Isak Hansen-Aaroeen")
    assert session.get(m.Player, isak.player_id).name == "Isak Hansen-Aaröen"

    # Fetched again, unchanged: no second version, just a later "last seen".
    again = store(session, "sportsgambler_detail_confirmed", at=LISTED + timedelta(minutes=10))
    assert again is None or again.counts.get("same") == 1
    assert count(session, m.Lineup) == 1


def test_a_reparse_stores_no_lineup_twice(session):
    """A reparse replays the pages oldest first. Each is compared with the version in force
    at its own time, not the newest: a predicted page replayed after the confirmed one is
    stored already, not a new version (2026-11-16)."""
    ingest(session, *SCORITO_ROUND7)
    confirmed = body("sportsgambler_detail_confirmed")
    predicted = confirmed.replace(b"Confirmed Lineup", b"Predicted Lineup")
    store(session, "sportsgambler_detail_confirmed", predicted, at=LISTED - timedelta(hours=2))
    store(session, "sportsgambler_detail_confirmed", confirmed, at=LISTED)
    before = [(v.id, v.kind, v.observed_at) for v in session.scalars(select(m.Lineup))]
    assert sorted(k for _, k, _ in before) == ["confirmed", "predicted"]

    report = service.reparse(session, "sportsgambler.lineup")
    assert report["parsed"] == 2 and report["failed"] == 0
    assert [(v.id, v.kind, v.observed_at) for v in session.scalars(select(m.Lineup))] == before


def test_rematch_fills_names_left_empty_and_previews_first(session):
    """`topscout rematch-lineups` for versions stored before the matcher learned a
    spelling: it previews, then fills only the empty rows, each against the market of its
    own version's time."""
    ingest(session, *SCORITO_ROUND7)
    store(session, "sportsgambler_detail_confirmed")
    rows = session.scalars(select(m.LineupPlayer).order_by(m.LineupPlayer.id)).all()
    placed = {r.id: r.player_id for r in rows}
    isak = next(r for r in rows if r.name == "Isak Hansen-Aaroeen")
    isak.player_id = None  # as the old matcher left it
    session.flush()

    preview = rematch(session, write=False)
    assert [(r.name, r.player, r.rows) for r in preview] == [
        ("Isak Hansen-Aaroeen", "Isak Hansen-Aaröen", 1)
    ]
    session.refresh(isak)
    assert isak.player_id is None  # nothing written yet

    assert rematch(session, write=True) == preview
    session.flush()
    assert {r.id: r.player_id for r in rows} == placed  # filled, nothing else moved
    assert rematch(session, write=False) == []  # and nothing left to do


def test_a_version_seen_again_fills_in_a_name_it_missed(session):
    """A name the matcher could not place when the version came in (here: wiped, as an
    older parser left it) gets its player when the same version is read again; one it
    placed is never changed."""
    ingest(session, *SCORITO_ROUND7)
    store(session, "sportsgambler_detail_confirmed")
    rows = session.scalars(select(m.LineupPlayer).order_by(m.LineupPlayer.id)).all()
    placed = {r.id: r.player_id for r in rows if r.player_id is not None}
    isak = next(r for r in rows if r.name == "Isak Hansen-Aaroeen")
    isak.player_id = None
    other = next(r for r in rows if r.player_id is not None and r.id != isak.id)
    other.player_id = isak_id = placed[isak.id]  # placed wrongly before: left alone
    session.flush()

    again = store(session, "sportsgambler_detail_confirmed", at=LISTED + timedelta(minutes=10))
    assert again is None or again.counts.get("same") == 1
    session.refresh(isak)
    session.refresh(other)
    assert isak.player_id == placed[isak.id]
    assert other.player_id == isak_id
    assert count(session, m.Lineup) == 1


# --- deadlines that move ----------------------------------------------------------------------


def moved_structure(delta: timedelta) -> bytes:
    data = json.loads(body("market_structure"))
    for phase in data["Content"]["MarketPhases"]:
        for r in phase["MarketRounds"]:
            if r["Order"] == 8:
                shifted = datetime.fromisoformat(r["Deadline"]) + delta
                r["Deadline"] = shifted.isoformat()
    data["Content"]["MarketRounds"] = []
    return json.dumps(data).encode()


def test_a_moved_deadline_is_recorded_and_told_once(session, monkeypatch):
    ingest(session, "market_structure")
    report = store(session, "market_structure", moved_structure(timedelta(days=1)),
                   at=datetime(2026, 9, 24, tzinfo=UTC))  # fmt: skip
    assert report.counts["deadlines_moved"] == 1
    change = session.scalar(select(m.RoundDeadlineChange))
    assert (change.previous_at, change.deadline_at) == (
        R8_DEADLINE,
        R8_DEADLINE + timedelta(days=1),
    )
    [alert] = alerts.open_alerts(session, "deadline_moved")
    assert alert.severity == "info" and "Fri 09 Oct 20:00 -> Sat 10 Oct 20:00" in alert.summary

    pings: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        tasks, "ping", lambda url, client=None, body=None: pings.append((url, body))
    )
    monkeypatch.setattr(tasks.settings(), "healthchecks_alerts_ping_url", "https://hc.example/x")
    session.commit()
    tasks.notify_owner(timestamp=0)
    assert pings[-1][0].endswith("/fail") and "Round 8 deadline moved" in pings[-1][1]
    tasks.notify_owner(timestamp=0)
    assert pings[-1] == ("https://hc.example/x", None)  # a notice is told once


def test_sportsgambler_catches_a_moved_first_match(session):
    """Scorito's round 8 deadline and first kickoff say 17:00 UTC; sportsgambler lists
    that match at 18:00 UTC. The deadline is suspect until Scorito catches up."""
    ingest(session, "market_structure", "teams")
    season = session.scalar(select(m.Season))
    r8 = session.scalar(select(m.Round).where(m.Round.number == 8))
    clubs = {c.short_name: c.id for c in session.scalars(select(m.Club))}
    fixture = m.Fixture(
        season_id=season.id, round_id=r8.id, home_club_id=clubs["PSV"],
        away_club_id=clubs["HEE"], kickoff_at=R8_DEADLINE, status="scheduled",
        scorito_match_id=1, provenance="scorito",
    )  # fmt: skip
    session.add(fixture)
    session.flush()
    store(session, "sportsgambler_list")
    assert alerts.open_alerts(session) == []  # agrees with Scorito

    fixture.kickoff_at = r8.deadline_at = R8_DEADLINE - timedelta(hours=1)
    session.flush()
    store(session, "sportsgambler_list", at=LISTED + timedelta(hours=1))
    kinds = {(a.kind, a.severity) for a in alerts.open_alerts(session)}
    assert kinds == {("kickoff_moved", "info"), ("deadline_suspect", "warning")}
    [suspect] = alerts.open_alerts(session, "deadline_suspect")
    assert "first match moved to Fri 09 Oct 20:00" in suspect.summary

    fixture.kickoff_at = r8.deadline_at = R8_DEADLINE  # Scorito catches up
    session.flush()
    store(session, "sportsgambler_list", at=LISTED + timedelta(hours=2))
    assert alerts.open_alerts(session) == []


def test_scorito_lineups_before_kickoff_are_a_lineup_not_appearances(session):
    ingest(session, *SCORITO_ROUND7[:10])  # up to the round's matches, no overviews
    data = json.loads(body("match_overview_64724"))
    data["Content"].update(MatchStatus=0, MatchPhaseType=0, MatchEvents=[], PlayMinuteTotal=0)
    for side in ("HomeTeamLineup", "AwayTeamLineup"):
        for group in ("Lineup", "Substitutes"):
            for p in data["Content"][side][group]:
                p["MinutesPlayed"] = 0
    report = store(session, "match_overview_64724", json.dumps(data).encode())
    assert report.counts["lineup_new"] == 1
    assert count(session, m.Appearance) == 0
    lineup = session.scalar(select(m.Lineup))
    assert (lineup.source, lineup.kind) == ("scorito", "confirmed")
    roles = session.scalars(
        select(m.LineupPlayer.role).where(m.LineupPlayer.lineup_id == lineup.id)
    )
    assert list(roles).count("starting") == 22


# --- the agent around the deadline ----------------------------------------------------------


def state_with_round8(tmp_path) -> State:
    state = State(tmp_path / "state.json")
    state.learn(load("market_structure"))
    state.round_matches[7347] = [1, 2]
    state.kickoffs = {1: (R8_DEADLINE, False), 2: (R8_DEADLINE + timedelta(days=1), False)}
    return state


def test_the_last_two_hours_check_every_half_hour(tmp_path):
    state = state_with_round8(tmp_path)
    now = R8_DEADLINE - timedelta(minutes=100)
    for d in plan(state, SEASON, now - timedelta(minutes=35)):
        state.fetched[d.request.key] = (now - timedelta(minutes=35)).isoformat()
    due = {d.request.adapter for d in plan(state, SEASON, now)}
    assert {scorito.MARKET_STRUCTURE, scorito.MATCHES} <= due
    assert scorito.AVAILABILITY not in due  # 404 for every round: not polled
    assert scorito.MATCH_OVERVIEW not in due  # lineups not out yet


def test_each_match_s_lineups_are_polled_from_60_minutes_before_its_kickoff(tmp_path):
    state = state_with_round8(tmp_path)

    def polled(at):
        return [
            d.request.params["match_id"]
            for d in plan(state, SEASON, at)
            if d.why == "lineups (before kickoff)"
        ]

    assert polled(R8_DEADLINE - timedelta(minutes=65)) == []
    assert polled(R8_DEADLINE - timedelta(minutes=40)) == [1]  # the Saturday match waits
    key = scorito.match_overview(SEASON, 7347, 1).key
    state.fetched[key] = (R8_DEADLINE - timedelta(minutes=40)).isoformat()
    assert polled(R8_DEADLINE - timedelta(minutes=37)) == []
    assert polled(R8_DEADLINE - timedelta(minutes=35)) == [1]  # the next run
    assert polled(R8_DEADLINE + timedelta(hours=1)) == []  # kicked off; Saturday's not yet
    # After the deadline round 8 is the round being played: Saturday's match is polled too.
    assert polled(R8_DEADLINE + timedelta(days=1, minutes=-30)) == [2]


def test_a_straggler_is_followed_until_it_is_played(tmp_path):
    state = State(tmp_path / "state.json")
    state.learn(load("market_structure"))
    r1 = next(r for r in state.rounds if r.number == 1)
    postponed = r1.deadline + timedelta(days=40)  # played weeks late
    state.round_matches[r1.id] = [99]
    state.kickoffs[99] = (postponed, False)
    now = postponed + timedelta(hours=3)
    due = {(d.request.adapter, d.why) for d in plan(state, SEASON, now)}
    assert (scorito.MATCH_OVERVIEW, "straggler lineups") in due
    assert (scorito.MATCHES, "straggler results") in due

    state.kickoffs[99] = (postponed, True)  # played
    done = {
        (d.request.adapter, d.why) for d in plan(state, SEASON, now + timedelta(days=1, hours=1))
    }
    assert {
        (scorito.MATCH_OVERVIEW, "straggler lineups"),
        (scorito.POINTS, "straggler points"),
    } <= done
    for d in plan(state, SEASON, now + timedelta(days=1, hours=1)):
        state.fetched[d.request.key] = (now + timedelta(days=1, hours=1)).isoformat()
    after = plan(state, SEASON, now + timedelta(days=3))
    assert not [d for d in after if d.why.startswith("straggler")]


# --- the box's sportsgambler planner --------------------------------------------------------


def test_sportsgambler_is_polled_around_kickoff(session):
    ingest(session, "market_structure", "teams")
    season = session.scalar(select(m.Season))
    clubs = {c.short_name: c.id for c in session.scalars(select(m.Club))}
    session.add(
        m.Fixture(
            season_id=season.id, home_club_id=clubs["PSV"], away_club_id=clubs["HEE"],
            kickoff_at=R8_DEADLINE, status="scheduled", scorito_match_id=1, provenance="scorito",
        )
    )  # fmt: skip
    store(session, "sportsgambler_list", at=LISTED)
    session.flush()
    assert tasks.sportsgambler_due(session, LISTED + timedelta(minutes=5)) == []

    before = R8_DEADLINE - timedelta(minutes=60)
    store(session, "sportsgambler_list", at=before - timedelta(minutes=20))
    due = tasks.sportsgambler_due(session, before)
    adapters = [(r.adapter, r.params.get("sportsgambler_id")) for r in due]
    assert ("sportsgambler.list", None) in adapters  # every 10 min near a kickoff
    assert ("sportsgambler.lineup", 5781762) in adapters


def test_the_round_after_next_gets_its_kickoffs_daily(tmp_path):
    state = state_with_round8(tmp_path)
    state.round_matches[7348] = [3]  # round 9
    due = plan(state, SEASON, R8_DEADLINE - timedelta(days=10))
    assert any(d.request.adapter == scorito.MATCHES and d.request.params["market_round_id"] == 7348
               for d in due)  # fmt: skip


def test_scorito_catching_up_resolves_the_notice(session):
    """sportsgambler's list flags a moved match; when Scorito's own kickoffs arrive and
    agree, the notice resolves without waiting for the list to change."""
    ingest(session, "market_structure", "teams")
    season = session.scalar(select(m.Season))
    r8 = session.scalar(select(m.Round).where(m.Round.number == 8))
    clubs = {c.short_name: c.id for c in session.scalars(select(m.Club))}
    session.add(
        m.Fixture(
            season_id=season.id, round_id=r8.id, home_club_id=clubs["PSV"],
            away_club_id=clubs["HEE"], kickoff_at=R8_DEADLINE - timedelta(hours=2),
            status="scheduled", scorito_match_id=64999, provenance="scorito",
        )
    )  # fmt: skip
    session.flush()
    store(session, "sportsgambler_list")
    assert [a.kind for a in alerts.open_alerts(session)] == ["kickoff_moved"]

    doc = [{"MatchId": 64999, "HomeTeamId": 7, "AwayTeamId": 4, "Status": 0,
            "MatchPhaseType": 0, "MatchDate": "2026-10-09T18:00:00"}]  # fmt: skip
    data = json.dumps({"ResultCode": 0, "Content": doc}).encode()
    store(session, "matches_7346", data, at=LISTED + timedelta(hours=1))
    assert alerts.open_alerts(session) == []
