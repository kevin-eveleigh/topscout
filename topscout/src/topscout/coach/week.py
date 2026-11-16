"""The "This week" view as plain data: the next deadline, the recommendation against
what the user submitted, their players' availability, and last round's result; and,
while the news layer is open to the user, Opstellingsnieuws (`news_feed`). Without it
the view has no news key at all (R22).

A friend who never syncs still gets advice from their last roster, with its sync date
(Edge cases).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.prediction import points as prediction_points_for
from topscout.coach import explain, lineup, news_feed, results, teams
from topscout.coach.recommend import latest, match_of_the_week
from topscout.core import models as m
from topscout.notify import news as newsfeed
from topscout.projections.explanation import Explanation, Match

AVAILABILITY_WINDOW = timedelta(days=7)


def _names(session: Session, player_ids, at: datetime, season_id: int) -> dict[int, dict]:
    ids = sorted(set(player_ids))
    if not ids:
        return {}
    listings = teams.listings_for(session, season_id, ids, at)
    names = dict(
        session.execute(select(m.Player.id, m.Player.name).where(m.Player.id.in_(ids))).all()
    )
    clubs = dict(session.execute(select(m.Club.id, m.Club.short_name)).all())
    return {
        p: {
            "name": names.get(p, "?"),
            "club": clubs.get(listings[p].club_id) if p in listings else None,
            "position": listings[p].position if p in listings else "?",
        }
        for p in ids
    }


def _order(line: dict) -> tuple:
    roles = {"xi": 0, "bench": 1, "tribune": 2, None: 3}
    pos = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}
    return (
        roles[line.get("role")],
        pos.get(line["position"], 9),
        -(line.get("xp") or 0),
        line["name"],
    )


def week_view(session: Session, user_id: int, now: datetime) -> dict[str, Any]:
    rnd = teams.next_round(session, now)
    season_id = rnd.season_id if rnd else None
    if season_id is None:
        last = teams.last_round(session, now)
        season_id = last.season_id if last else None
    team = (
        session.scalar(
            select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == season_id)
        )
        if season_id
        else None
    )
    roster = teams.current_roster(session, team.id) if team else None
    out: dict[str, Any] = {
        "round": rnd.number if rnd else None,
        "deadline_at": rnd.deadline_at if rnd else None,
        "deadline_moved_from": None,
        "captain_factor": None,
        "has_team": roster is not None,
        "last_synced_at": team.last_synced_at if team else None,
        "squad_updated_at": roster.created_at if roster else None,
        "recommendation": None,
        "selection": None,
        "availability": [],
        "last_round": None,
    }
    if rnd is not None:
        out["captain_factor"] = teams.ruleset_for(session, rnd.season_id).captain_factor_for(
            rnd.number
        )
        moved = session.scalars(
            select(m.RoundDeadlineChange)
            .where(m.RoundDeadlineChange.round_id == rnd.id)
            .order_by(m.RoundDeadlineChange.observed_at.desc())
            .limit(1)
        ).first()
        if moved and moved.deadline_at == rnd.deadline_at and moved.previous_at:
            out["deadline_moved_from"] = moved.previous_at
    if team is None or roster is None:
        return out
    squad = teams.roster_players(session, roster.id)
    info = _names(session, squad, now, team.season_id)
    sel = (
        session.scalar(
            select(m.RoundSelection).where(
                m.RoundSelection.team_id == team.id, m.RoundSelection.round_id == rnd.id
            )
        )
        if rnd
        else None
    )
    rec = latest(session, team.id, rnd.id) if rnd else None
    if rec is not None:
        transfer = _transfer(session, rec.detail.get("transfer"), now, team.season_id)
        run = session.get(m.ProjectionRun, rec.checked_run_id) if rec.checked_run_id else None
        role = {**dict.fromkeys(rec.starters, "xi"), **dict.fromkeys(rec.bench, "bench"),
                **dict.fromkeys(rec.tribune, "tribune")}  # fmt: skip
        extra = _names(
            session, [int(p) for p in rec.detail.get("players", {})], now, team.season_id
        )
        explained = _explained(rec)
        fixtures = _fixtures(session, explained.values())
        lines = []
        for pid_s, d in rec.detail.get("players", {}).items():
            pid = int(pid_s)
            ex = explained[pid_s]
            meta = info.get(pid) or extra.get(pid) or {"name": "?", "club": None, "position": "?"}
            calc = ex.calculation()
            lines.append({
                "player_id": pid, **meta, "role": role.get(pid),
                "captain": pid == rec.captain_player_id, "xp": d.get("xp"),
                "p_start": d.get("p_start"), "vs_normal": calc.vs_normal if calc else None,
                "availability": ex.availability,
                "lineup_notes": [{"kind": n.kind, "role": n.role} for n in ex.notes],
                "on_market": d.get("on_market", True),
                "fixtures": _fixture_lines(fixtures, ex, meta.get("club")),
                "breakdown": explain.breakdown(session, ex, meta.get("club")),
            })  # fmt: skip
        out["recommendation"] = {
            "id": rec.id,
            "status": rec.status,
            "created_at": rec.created_at,
            "checked_at": rec.checked_at,
            "data_as_of": run.as_of if run else None,
            "expected_points": rec.detail.get("expected_points")
            or (float(rec.expected_points) if rec.expected_points is not None else None),
            "captain_factor": rec.detail.get("captain_factor"),
            "changed_since_seen": sel is None
            or sel.seen_recommendation_id is None
            or sel.seen_recommendation_id != rec.id,
            "players": sorted(lines, key=_order),
            "prediction": _prediction(session, rec.prediction),
            "transfer": _current_subs(session, team, roster, rnd, transfer),
        }
    if sel is not None and sel.status != "recommended":
        slots = dict(
            session.execute(
                select(m.RoundSelectionSlot.player_id, m.RoundSelectionSlot.role).where(
                    m.RoundSelectionSlot.selection_id == sel.id
                )
            ).all()
        )
        lines = [
            {"player_id": p, **info.get(p, {"name": "?", "club": None, "position": "?"}),
             "role": slots.get(p), "captain": p == sel.captain_player_id}
            for p in squad
        ]  # fmt: skip
        judged = lineup.advice(session, team, rnd, sel)
        cmp = lineup.compare(session, rnd, team.season_id, sel, judged, points=False, expected=True)
        out["selection"] = {
            "status": sel.status,
            "source": sel.source,
            "submitted_at": sel.submitted_at,
            "locked_at": sel.locked_at,
            "updated_at": sel.updated_at,
            "roles_known": bool(slots),
            "players": sorted(lines, key=_order),
            "prediction": sel.prediction,
            # The lineup, captain and prediction all equal the advice (None: no advice).
            "matches_recommendation": cmp["same"] if cmp else None,
            "differences": _named(session, cmp, info, team.season_id, now),
            # Entered by hand, then the advice changed ("Nieuw advies gebruiken").
            "advice_changed": bool(
                sel.source == "manual" and cmp and not cmp["same"]
                and judged.created_at > sel.updated_at
            ),
        }  # fmt: skip
    out["availability"] = _availability(session, squad, info, now)
    out["last_round"] = _last_result(session, team, now)
    if newsfeed.visible_to(session, user_id):
        out["news"] = news_feed.feed(session, squad, info, now)
    return out


def _explained(rec: m.Recommendation | None) -> dict[str, Explanation]:
    """Per player (the detail's own keys): the advice's copy of his projection's
    explanation."""
    players = rec.detail.get("players", {}) if rec else {}
    return {pid: Explanation.of_advice(d) for pid, d in players.items()}


def _fixtures(session: Session, explained) -> dict[int, tuple[str, str, datetime]]:
    """fixture id -> (home club, away club, kickoff) for the fixtures these players play."""
    ids = {match.fixture_id for ex in explained for match in ex.matches}
    if not ids:
        return {}
    clubs = dict(session.execute(select(m.Club.id, m.Club.short_name)).all())
    return {
        f.id: (clubs.get(f.home_club_id, "?"), clubs.get(f.away_club_id, "?"), f.kickoff_at)
        for f in session.scalars(select(m.Fixture).where(m.Fixture.id.in_(ids)))
    }


def _fixture_lines(fixtures, ex: Explanation, club: str | None) -> list[dict]:
    """His matches of the round that are (still) on the schedule."""
    return [_fixture_line(fixtures, mt, club) for mt in ex.matches if mt.fixture_id in fixtures]


def _fixture_line(fixtures, match: Match, club: str | None) -> dict:
    home, away, kickoff = fixtures[match.fixture_id]
    is_home = club == home
    return {
        "opponent": away if is_home else home,
        "home": is_home,
        "kickoff_at": kickoff,
        "p_start": match.p_start,
        "attack": match.factor("attack"),
        "clean_sheet": match.factor("clean_sheet"),
        "result": match.factor("result"),
    }


def _current_subs(
    session: Session, team: m.Team, roster: m.TeamRoster, rnd: m.Round, transfer: dict | None
) -> dict | None:
    """The stored advice against the subs used now: a count the user just gave shows at
    once, and advice solved for a different count shows no plans until the re-solve."""
    if transfer is None:
        return None
    count = teams.ruleset_for(session, team.season_id).half_for(rnd.number).golden_subs.count
    used = teams.golden_subs_used(session, team, roster, rnd.number)
    left = max(0, count - (used or 0))
    stale = transfer["subs_left"] != left
    return {
        **transfer,
        "count": count,
        "subs_left": left,
        "subs_used_known": used is not None,
        "recomputing": stale,
        "options": [] if stale else transfer["options"],
    }


def _transfer(session: Session, advice: dict | None, now, season_id: int) -> dict | None:
    if not advice:
        return None
    best = {k: advice.get(k) for k in ("status", "gain_points", "swaps")}
    # Recommendations stored before the options existed hold only the best plan.
    options = advice.get("options", [best] if advice.get("swaps") else [])
    ids = [p for o in options for s in o["swaps"] for p in (s["out"], s["in"])]
    meta = _names(session, ids, now, season_id)
    # What the model assumes about a player who is not fully available (the label under
    # his name): the same effective state the model and the alerts read.
    states = {
        a.player_id: a
        for a in session.scalars(
            select(m.AvailabilityState).where(
                m.AvailabilityState.player_id.in_(ids), m.AvailabilityState.status != "available"
            )
        )
    }
    blank = {"name": "?", "club": None, "position": "?"}

    def player(pid: int) -> dict:
        a = states.get(pid)
        return {
            "player_id": pid,
            **meta.get(pid, blank),
            "availability": a and {
                "status": a.status, "reason": a.reason,
                "expected_return": a.expected_return.isoformat() if a.expected_return else None,
            },
        }  # fmt: skip

    return {
        "subs_left": advice["subs_left"],
        "subs_used_known": advice["subs_used_known"],
        "bonus": advice.get("bonus", 250),
        "options": [
            {
                "gain_points": o.get("gain_points") or 0.0,
                "exact": o.get("status") in ("optimal", "no_subs_left"),
                "swaps": [
                    {"round": s["round"], "out": player(s["out"]), "in": player(s["in"])}
                    for s in o["swaps"]
                ],
            }
            for o in options
        ],
        "exact": advice.get("status") in ("optimal", "no_subs_left"),
    }


def _prediction(session: Session, pred: dict | None) -> dict | None:
    if not pred:
        return None
    fixture = session.get(m.Fixture, pred["fixture_id"])
    clubs = {c.id: c.short_name for c in session.scalars(select(m.Club))}
    return {
        "home_club": clubs.get(pred["home_club_id"], "?"),
        "away_club": clubs.get(pred["away_club_id"], "?"),
        "kickoff_at": fixture.kickoff_at if fixture else None,
        "home": pred["home"],
        "away": pred["away"],
        "p_outcome": pred.get("p_outcome"),
        "p_exact": pred.get("p_exact"),
        "expected_points": pred.get("expected_points"),
    }


def _availability(session, squad, info, now) -> list[dict]:
    """Owned players who are not fully available, and recent changes."""
    rows = session.scalars(
        select(m.AvailabilityState).where(m.AvailabilityState.player_id.in_(squad))
    ).all()
    out = []
    for s in rows:
        if s.status == "available" and now - s.changed_at > AVAILABILITY_WINDOW:
            continue
        out.append({
            "player_id": s.player_id, "name": info.get(s.player_id, {}).get("name", "?"),
            "club": info.get(s.player_id, {}).get("club"),
            "status": s.status, "reason": s.reason,
            "expected_return": s.expected_return.isoformat() if s.expected_return else None,
            "changed_at": s.changed_at,
        })  # fmt: skip
    return sorted(out, key=lambda a: ({"out": 0, "doubtful": 1}.get(a["status"], 2), a["name"]))


def _last_result(session, team, now) -> dict | None:
    sel = session.scalars(
        select(m.RoundSelection)
        .join(m.Round, m.Round.id == m.RoundSelection.round_id)
        .where(m.RoundSelection.team_id == team.id, m.Round.deadline_at <= now)
        .order_by(m.Round.deadline_at.desc())
        .limit(1)
    ).first()
    if sel is None:
        return None
    num = lambda v: float(v) if v is not None else None  # noqa: E731
    rnd = session.get(m.Round, sel.round_id)
    entered = bool(lineup.roles_of(session, sel))
    toto, extra = prediction_points_for(teams.ruleset_for(session, rnd.season_id))
    motw = match_of_the_week(session, rnd)
    return {
        "round": rnd.number,
        "status": sel.status,
        # All its matches played (or Scorito called it definitive). Not `status == "scored"`:
        # a round nobody synced keeps its selection `recommended` after it is scored.
        "done": results.complete(session, rnd, now),
        "unconfirmed": sel.unconfirmed,
        "points_actual": num(sel.points_actual),
        "prediction_points": sel.prediction_points,
        "recommended_points": num(sel.recommended_points),
        "recommended_prediction_points": sel.recommended_prediction_points,
        "advice": _past_advice(session, team, sel, rnd),
        "entered": entered,
        "source": sel.source if entered else None,
        # The entered prediction on the score so far, like the advice's (`advice`).
        "prediction_points_live": results.prediction_score(
            sel.prediction, motw, toto, extra, live=True
        )
        if entered
        else None,
        "differences": _named(
            session,
            lineup.compare(
                session,
                rnd,
                team.season_id,
                sel,
                lineup.advice(session, team, rnd, sel),
                points=True,
            ),
            {},
            team.season_id,
            rnd.deadline_at,
        ),
    }


def _named(session, cmp: dict | None, info: dict, season_id: int, at: datetime) -> dict | None:
    """A comparison (`lineup.compare`) with each player's name, club and position."""
    if cmp is None:
        return None
    missing = [p["player_id"] for p in cmp["players"] if p["player_id"] not in info]
    names = {**_names(session, missing, at, season_id), **info}
    unknown = {"name": "?", "club": None, "position": "?"}
    return {
        **cmp,
        "players": [{**p, **names.get(p["player_id"], unknown)} for p in cmp["players"]],
    }


def _past_advice(
    session: Session, team: m.Team, sel: m.RoundSelection, rnd: m.Round
) -> dict | None:
    """The advice a past round is judged against, player by player on the official points:
    what each counted (the bench at its weight, the captain at his factor), or None while
    his club still has a match to play."""
    rec = session.get(m.Recommendation, sel.recommendation_id) if sel.recommendation_id else None
    if rec is None or rec.status != "ok":
        return None
    rules = teams.ruleset_for(session, rnd.season_id)
    ids = [*rec.starters, *rec.bench]
    meta = _names(session, ids, rnd.deadline_at, team.season_id)
    counted = results.counter(session, rnd, team.season_id, ids)

    def line(pid: int, role: str) -> dict:
        captain = pid == rec.captain_player_id
        points = counted(pid, role, captain)
        return {"player_id": pid, **meta[pid], "role": role, "captain": captain, "points": points}

    pos = {"GK": 0, "DEF": 1, "MID": 2, "FWD": 3}
    players = [line(p, "xi") for p in rec.starters] + [line(p, "bench") for p in rec.bench]
    players.sort(
        key=lambda x: (x["role"] != "xi", pos.get(x["position"], 9), -(x["points"] or 0), x["name"])
    )
    # The prediction on the score so far while the match is on: it becomes the final
    # points once Scorito closes the match (which can take a day).
    motw = match_of_the_week(session, rnd)
    toto, extra = prediction_points_for(rules)
    scored = motw is not None and motw.status in ("live", "played") and motw.home_score is not None
    return {
        "players": players,
        "prediction": _prediction(session, rec.prediction),
        "score": [motw.home_score, motw.away_score] if scored else None,
        "live": scored and motw.status != "played",
        "prediction_points": results.prediction_score(rec.prediction, motw, toto, extra, live=True),
    }


def lineup_view(session: Session, team: m.Team, rnd: m.Round, now: datetime) -> dict[str, Any]:
    """`/opstelling/N`: the round's 18 with what was entered, else the advice to start
    from, and the advice's own roles to mark the differences."""
    sel = lineup.selection_of(session, team, rnd)
    rec = lineup.advice(session, team, rnd, sel)
    roles = lineup.roles_of(session, sel)
    adv = lineup.advice_roles(rec) if rec else {}
    entered = bool(roles)
    ids = lineup.squad(session, team, rnd, sel, rec)
    at = now if now < rnd.deadline_at else rnd.deadline_at
    info = _names(session, ids, at, team.season_id)
    captain = sel.captain_player_id if entered else rec.captain_player_id if rec else None
    detail = rec.detail.get("players", {}) if rec else {}
    explained = _explained(rec)
    fixtures = _fixtures(session, explained.values())

    def labels(p: int) -> dict:
        """What the shirt's rows show, as on Deze week: xP, the start chance, and each
        match with the points if he starts against his normal match (the detail's ±)."""
        d = detail.get(str(p))
        if not d:
            return {}
        ex = explained[str(p)]
        calc = ex.calculation()
        return {
            "xp": d.get("xp"),
            "p_start": calc.start_chance if calc else d.get("p_start"),
            "vs_normal": calc.vs_normal if calc else None,
            "fixtures": _fixture_lines(fixtures, ex, info[p]["club"]),
        }

    players = [
        {"player_id": p, **info[p], "role": roles.get(p) or adv.get(p), "captain": p == captain,
         "advice_role": adv.get(p), "advice_captain": bool(rec) and p == rec.captain_player_id,
         **labels(p)}
        for p in ids
    ]  # fmt: skip
    motw = match_of_the_week(session, rnd)
    clubs = dict(session.execute(select(m.Club.id, m.Club.short_name)).all())
    score = lambda pred: {"home": pred["home"], "away": pred["away"]} if pred else None  # noqa: E731
    return {
        "round": rnd.number,
        "deadline_at": rnd.deadline_at,
        "deadline_passed": now >= rnd.deadline_at,
        "entered": entered,
        "source": sel.source if entered else None,
        "updated_at": sel.updated_at if entered else None,
        "has_advice": rec is not None,
        "players": sorted(players, key=_order),
        "prediction": score(sel.prediction if entered else rec.prediction if rec else None),
        "advice_prediction": score(rec.prediction) if rec else None,
        "match": {
            "home_club": clubs.get(motw.home_club_id, "?"),
            "away_club": clubs.get(motw.away_club_id, "?"),
            "kickoff_at": motw.kickoff_at,
        }
        if motw
        else None,
        "differences": _named(
            session,
            lineup.compare(session, rnd, team.season_id, sel, rec, points=False),
            info,
            team.season_id,
            at,
        ),
    }


def history_view(session: Session, team: m.Team, now: datetime) -> dict[str, Any]:
    """`/rondes`: every played round, the user's points next to the advice's."""
    out = lineup.history(session, team, now)
    rounds = {
        r.number: r
        for r in session.scalars(select(m.Round).where(m.Round.season_id == team.season_id))
    }
    for row in out["rounds"]:
        row["differences"] = _named(
            session, row["differences"], {}, team.season_id, rounds[row["round"]].deadline_at
        )
    out["season"] = session.get(m.Season, team.season_id).slug
    return out
