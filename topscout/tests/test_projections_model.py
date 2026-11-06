"""Projection model v1 (slice 4): what it learns, blank and double rounds, the live-only
availability and lineup rules, odds, and determinism."""

from __future__ import annotations

import dataclasses
import random
from datetime import timedelta

import pytest

from topscout.core import models as m
from topscout.projections import model, runs
from topscout.projections.asof import build_inputs

import projection_world as pw

CUTOFF = pw.deadline(7)


def by_player(projections, round_no=7):
    return {p.player_id: p for p in projections if p.round_number == round_no}


@pytest.fixture
def world(session):
    return pw.build(session, played_rounds=6)


def test_it_learns_who_starts_and_who_scores(session, world):
    got = by_player(model.project(build_inputs(session, world.season, CUTOFF, (7,))))
    starter, bench = world.players[(0, 2)].id, world.players[(0, 1)].id
    assert got[starter].p_start > 0.9 and got[bench].p_start < 0.3
    scorer, other = world.players[(0, 9)].id, world.players[(0, 10)].id
    assert got[scorer].xp > got[other].xp > got[bench].xp
    assert all(0 <= p.p_start <= p.p_play <= 1 for p in got.values())  # xp may be < 0


def test_stronger_opponents_lower_the_attack(session, world):
    got = by_player(model.project(build_inputs(session, world.season, CUTOFF, (7,))))
    for f in world.fixtures[7]:
        home = next(
            p
            for (c, s), p in world.players.items()
            if s == 9 and world.clubs[c].id == f.home_club_id
        )
        mult = got[home.id].components["fixtures"][0]["mult"]
        assert len(mult) == 4 and all(v > 0 for v in mult)
    base = by_player(model.project(build_inputs(session, world.season, CUTOFF, (7,)),
                                   model.Params(variant="base")))  # fmt: skip
    assert all(base[p].components["fixtures"][0]["mult"] == [1.0] * 4 for p in base)


def test_blank_and_double_rounds_need_no_special_case(session, world):
    club0, club1 = world.clubs[0].id, world.clubs[1].id
    for f in world.fixtures[8]:  # club 0 blanks in round 8 ...
        if club0 in (f.home_club_id, f.away_club_id):
            session.delete(f)
    session.add(  # ... and club 1 plays twice in round 9
        m.Fixture(season_id=world.season.id, round_id=world.rounds[9].id, home_club_id=club1,
                  away_club_id=world.clubs[5].id, kickoff_at=pw.deadline(9) + timedelta(days=2),
                  status="scheduled", provenance="manual")
    )  # fmt: skip
    session.flush()
    got = model.project(build_inputs(session, world.season, CUTOFF, (7, 8, 9)))
    xp = {(p.player_id, p.round_number): p for p in got}
    p0, p1 = world.players[(0, 9)].id, world.players[(1, 9)].id
    assert xp[(p0, 8)].xp == 0 and xp[(p0, 8)].components["fixtures"] == []
    assert len(xp[(p1, 9)].components["fixtures"]) == 2
    assert xp[(p1, 9)].xp > xp[(p1, 7)].xp  # two matches beat one


def _signal(world, player, status, *, at, returns=None, prob=None, source="fcupdate"):
    return m.AvailabilitySignal(
        season_id=world.season.id, player_id=player.id, source=source, subject=str(player.id),
        status=status, play_probability=prob, expected_return=returns, observed_at=at,
        last_seen_at=at, content_hash=f"{player.id}{status}{at}", provenance=source,
    )  # fmt: skip


def test_availability_rules(session, world):
    out_long, back_soon, slipped, doubtful = (world.players[(i, 9)] for i in range(4))
    now = CUTOFF - timedelta(days=2)
    kick7 = min(f.kickoff_at for f in world.fixtures[7]).date()
    session.add_all([
        _signal(world, out_long, "out", at=now),  # no return date: out for every round
        _signal(world, back_soon, "out", at=now, returns=kick7 + timedelta(days=5)),
        # Return passed, and he hasn't played since: it slipped.
        _signal(world, slipped, "out", at=now, returns=CUTOFF.date() - timedelta(days=1)),
        _signal(world, doubtful, "doubtful", at=now, prob=0.25),
    ])  # fmt: skip
    session.flush()
    got = model.project(build_inputs(session, world.season, CUTOFF, (7, 8, 9)))
    xp = {(p.player_id, p.round_number): p.xp for p in got}
    assert xp[(out_long.id, 7)] == xp[(out_long.id, 9)] == 0
    assert xp[(back_soon.id, 7)] == 0 and xp[(back_soon.id, 8)] > 0
    assert xp[(slipped.id, 7)] == 0 and xp[(slipped.id, 9)] > 0  # holds only near-term
    before = build_inputs(session, world.season, now - timedelta(minutes=1), (7,))
    healthy = {(p.player_id, p.round_number): p.xp for p in model.project(before)}
    assert xp[(doubtful.id, 7)] == pytest.approx(0.25 * healthy[(doubtful.id, 7)], rel=0.05)
    assert xp[(doubtful.id, 9)] > xp[(doubtful.id, 7)]  # doubtful fades beyond ten days
    # blessuresenschorsingen leads: its 100% beats fcupdate's out (core.availability).
    session.add(_signal(world, out_long, "available", at=now + timedelta(hours=1),
                        source="blessuresenschorsingen"))  # fmt: skip
    session.flush()
    again = model.project(build_inputs(session, world.season, CUTOFF, (7,)))
    assert {p.player_id: p.xp for p in again}[out_long.id] > 0


def test_a_return_on_the_match_day_leaves_that_match_doubtful(session, world):
    """2026-11-06: blessuresenschorsingen dates a doubtful player's return to the match he
    is doubtful for (Brandt, 50%, back 08/11 for TWE-AJA on 08/11, read as 97% to start)."""
    player = world.players[(4, 9)]
    club = world.clubs[4].id
    day = min(f.kickoff_at for f in world.fixtures[7]
              if club in (f.home_club_id, f.away_club_id)).date()  # fmt: skip
    healthy = by_player(model.project(build_inputs(session, world.season, CUTOFF, (7,))))
    session.add(_signal(world, player, "doubtful", at=CUTOFF - timedelta(days=1), returns=day,
                        prob=0.5, source="blessuresenschorsingen"))  # fmt: skip
    session.flush()
    got = {(p.player_id, p.round_number): p for p in
           model.project(build_inputs(session, world.season, CUTOFF, (7, 8)))}  # fmt: skip
    assert got[(player.id, 7)].xp == pytest.approx(0.5 * healthy[player.id].xp, rel=0.05)
    assert got[(player.id, 8)].xp > got[(player.id, 7)].xp  # fit after that day


def test_a_statement_made_before_a_match_he_played_counts_no_more(session, world):
    starter = world.players[(0, 9)]
    last_match = max(f.kickoff_at for f in world.fixtures[6] if world.clubs[0].id in
                     (f.home_club_id, f.away_club_id))  # fmt: skip
    session.add(_signal(world, starter, "out", at=last_match - timedelta(days=1)))
    session.flush()
    got = by_player(model.project(build_inputs(session, world.season, CUTOFF, (7,))))
    assert got[starter.id].xp > 0 and "availability" not in got[starter.id].components


def test_a_played_match_without_its_minutes_yet_says_nothing_about_who_plays(session, world):
    """2026-10-11: Scorito marked FOR-TWE played while its lineups still had every player
    at 0 minutes, and its starters read as unused (Ihattaren 516 -> 197)."""
    inputs = build_inputs(session, world.season, CUTOFF, (7,))
    club = world.clubs[0].id
    played = [f for f in inputs.fixtures if f.played and club in (f.home_club_id, f.away_club_id)]
    last = max(played, key=lambda f: f.kickoff_at)
    mine = [a for a in inputs.appearances if a.fixture_id == last.id and a.club_id == club]
    assert mine
    zeroed = dataclasses.replace(inputs, appearances=tuple(
        dataclasses.replace(a, minutes=0) if a in mine else a for a in inputs.appearances
    ))  # fmt: skip
    without = dataclasses.replace(
        inputs, appearances=tuple(a for a in inputs.appearances if a not in mine)
    )
    starter = world.players[(0, 2)].id
    got = {name: by_player(model.project(x))[starter] for name, x in
           (("zeroed", zeroed), ("without", without), ("full", inputs))}  # fmt: skip
    assert got["zeroed"].p_start == got["without"].p_start > 0.9  # as if not in yet
    assert abs(got["zeroed"].p_start - got["full"].p_start) < 0.05


def _lineup(session, fixture, kind, entries, at):
    lu = m.Lineup(fixture_id=fixture.id, source="sportsgambler", kind=kind, observed_at=at,
                  last_seen_at=at, content_hash=f"{fixture.id}{kind}{at}",
                  provenance="sportsgambler")  # fmt: skip
    session.add(lu)
    session.flush()
    for player, role in entries:
        session.add(m.LineupPlayer(lineup_id=lu.id, side="home", role=role,
                                   player_id=player.id, name=player.name))  # fmt: skip
    session.flush()


def test_lineups_settle_or_nudge_who_starts(session, world):
    f = world.fixtures[7][0]
    home = next(i for i, c in enumerate(world.clubs) if c.id == f.home_club_id)
    xi = [world.players[(home, s)] for s in pw.STARTERS]
    benched, promoted = xi[1], world.players[(home, 1)]  # a defender out, the 2nd keeper in
    at = f.kickoff_at - timedelta(minutes=45)
    confirmed = [(p, "starting") for p in xi if p is not benched] + [
        (promoted, "starting"),
        (benched, "bench"),
    ]
    _lineup(session, f, "predicted", [(p, "starting") for p in xi], at - timedelta(days=2))
    predicted = by_player(model.project(build_inputs(session, world.season, at, (7,))))
    assert predicted[xi[0].id].p_start > 0.9
    assert predicted[promoted.id].p_start < 0.2  # not in the predicted XI: nudged down
    _lineup(session, f, "confirmed", confirmed, at)
    got = by_player(model.project(build_inputs(session, world.season, at, (7,))))
    assert got[promoted.id].p_start == 1.0 and got[benched.id].p_start == 0.0
    assert got[benched.id].p_play == pytest.approx(0.4)
    assert got[promoted.id].components["fixtures"][0]["lineup"] == "confirmed:starting"


def test_odds_named_by_team_feed_the_odds_variant(session, world):
    f = world.fixtures[7][0]
    home, away = session.get(m.Club, f.home_club_id), session.get(m.Club, f.away_club_id)
    for sel, odds in ((home.name, 1.5), ("Draw", 4.0), (away.name, 7.0)):
        session.add(m.OddsQuote(fixture_id=f.id, source="odds-api", bookmaker="b",
                                market_type="h2h", selection=sel, decimal_odds=odds,
                                fetched_at=CUTOFF - timedelta(days=1),
                                provenance="odds_api"))  # fmt: skip
    session.flush()
    inputs = build_inputs(session, world.season, CUTOFF, (7,))
    assert {o.side for o in inputs.odds} == {"home", "draw", "away"}
    assert f.id in model.odds_rates(inputs)
    plain = by_player(model.project(inputs, model.Params(variant="fixture")))
    odds = by_player(model.project(inputs, model.Params(variant="odds")))
    home_striker = next(p for (c, s), p in world.players.items()
                        if s == 9 and world.clubs[c].id == home.id)  # fmt: skip
    assert odds[home_striker.id].xp != plain[home_striker.id].xp


def test_the_same_inputs_give_the_same_run(session, world):
    inputs = build_inputs(session, world.season, CUTOFF, (7, 8))
    first = model.project(inputs)
    shuffled = list(inputs.listings)
    random.Random(4).shuffle(shuffled)
    again = model.project(dataclasses.replace(inputs, listings=tuple(shuffled)))
    assert [(p.player_id, p.round_number, p.xp, p.p_start) for p in first] == [
        (p.player_id, p.round_number, p.xp, p.p_start) for p in again
    ]
    a = runs.build(session, world.season, CUTOFF, (7, 8))
    b = runs.build(session, world.season, CUTOFF, (7, 8))
    rows = lambda r: sorted(  # noqa: E731
        (x.player_id, x.round_id, x.xp, x.p_start, x.band)
        for x in session.query(m.PlayerRoundProjection).filter_by(projection_run_id=r.id)
    )
    assert rows(a) == rows(b) and len(rows(a)) == 2 * 72
    assert a.as_of == CUTOFF and a.params["variant"] == "fixture" and a.completed_at


def test_unknown_variant_is_refused():
    with pytest.raises(ValueError):
        model.Params(variant="vibes")


def test_the_explanation_rebuilds_the_situation_factors(session, world):
    """Idea 7: from `why` alone, v1's chances by the usual formula, then the fitted
    factors for the stored situation, give the chances the xp used."""
    params = model.Params(calibration="situations-2024-25.json")
    inputs = build_inputs(session, world.season, pw.deadline(7) - timedelta(hours=2), (7,))
    checked = 0
    for p in model.project(inputs, params):
        why, (_, base_start, base_sub) = p.components["why"], p.components["usage"]
        started, subbed, total = why["totals"]
        k, (prior_start, prior_sub) = why["usage_k"], why["usage_prior"]
        raw_start = (started + k * prior_start) / (total + k)
        raw_sub = min((subbed + k * prior_sub) / (total + k), 1 - raw_start)
        fit = model.load_calibration(why["situation"]["calibration"])
        ps, pb = model.calibrate(fit, raw_start, raw_sub, why["situation"]["terms"])
        assert (ps, pb) == pytest.approx((base_start, base_sub), abs=2e-3)
        checked += 1
    assert checked > 50


def test_the_explanation_rebuilds_every_number(session, world):
    """The web app's 'how is this calculated' reads `components["why"]`: from it alone,
    the start and sub chances and the points per start and per sub must come out exactly."""
    inputs = build_inputs(session, world.season, pw.deadline(7) - timedelta(hours=2), (7, 8))
    checked = 0
    for p in model.project(inputs):
        c = p.components
        if "why" not in c:
            continue
        why, (matches, base_start, base_sub) = c["why"], c["usage"]
        started, subbed, total = why["totals"]
        k, (prior_start, prior_sub) = why["usage_k"], why["usage_prior"]
        assert sum(r[2] for r in why["recent"]) + why["prior_season"][2] == pytest.approx(
            total, abs=1e-3
        )
        assert len(why["recent"]) == matches
        ps = (started + k * prior_start) / (total + k)
        assert ps == pytest.approx(base_start, abs=2e-3)
        pb = min((subbed + k * prior_sub) / (total + k), 1 - ps)
        assert pb == pytest.approx(base_sub, abs=2e-3)
        for kind, rates in (("start", c["per_start"]), ("sub", c["per_sub"])):
            part = why[kind]
            for i, name in enumerate(model.PARTS):
                own = part["own"][name] or 0.0
                rebuilt = (own * part["n"] + why["rate_k"] * part["prior"][name]) / (
                    part["n"] + why["rate_k"]
                )
                assert rebuilt == pytest.approx(rates[i], abs=0.02), (p.player_id, kind, name)
        for f in c["fixtures"]:
            if f.get("lineup") is None:  # no lineup or availability adjustment here
                pts = sum(r * mlt for r, mlt in zip(c["per_start"][:4], f["mult"], strict=True))
                assert pts + c["per_start"][4] == pytest.approx(f["pts_start"], abs=0.2)
        checked += 1
    assert checked > 50


def test_situation_terms_read_the_matchday_squads():
    """Idea 7's inputs: newest first, S started, I came on, U unused sub, A not in squad."""
    terms = model.situation
    assert terms(["S", "S", "S"], "MID", 2_500_000) == ["pos_MID", "price_2-3", "last_S"]
    assert "out_2-3" in terms(["A", "A", "S", "S"], "FWD", 900_000)
    assert "out_4+" in terms(["A"] * 5 + ["S"], "DEF", 1_000_000)
    assert "back_2" in terms(["I", "A", "A", "S"], "GK", 1_000_000)
    assert "back_3" in terms(["S", "I", "A", "A", "A"], "GK", 1_000_000)
    assert "few_matches" in terms(["S"], "GK", 3_500_000)


def test_fitted_factors_move_the_chances_their_way(session, world):
    fit = model.load_calibration("situations-2024-25.json")
    ps, pb = model.calibrate(fit, 0.5, 0.3, ["pos_MID", "last_S"])
    assert ps > 0.5 and 0 <= pb <= 1 - ps
    ps_out, _ = model.calibrate(fit, 0.5, 0.3, ["pos_MID", "out_4+"])
    assert ps_out < 0.2
    inputs = build_inputs(session, world.season, CUTOFF, (7,))
    got = by_player(model.project(inputs, model.Params(calibration="situations-2024-25.json")))
    assert all(0 <= p.p_start <= p.p_play <= 1 for p in got.values())
    assert all("uncalibrated" in p.components for p in got.values())


# --- ideas 8 and 9: FotMob's expected goals -----------------------------------------------


def test_without_the_ideas_xg_changes_nothing(session, world):
    from topscout.projections import live

    before = build_inputs(session, world.season, CUTOFF, (7,))
    pw.add_xg(session, world, range(1, 7))
    after = build_inputs(session, world.season, CUTOFF, (7,))
    assert sum(f.home_xg is not None for f in after.fixtures) == 18
    assert all(a.xg is not None for a in after.appearances)
    xp = lambda inputs: [(p.player_id, p.xp) for p in model.project(inputs)]  # noqa: E731
    assert xp(before) == xp(after)
    # Players' xG alone doesn't rebuild a live run unless idea 9 reads it; a fixture's
    # xG does, since the match-of-the-week pick reads it.
    players_only = dataclasses.replace(after, fixtures=before.fixtures)
    off = model.Params()
    assert live.fingerprint(before, off) == live.fingerprint(players_only, off)
    on = model.Params(attack_xg_weight=0.5)
    assert live.fingerprint(before, on) != live.fingerprint(players_only, on)
    assert live.fingerprint(before, off) != live.fingerprint(after, off)


def test_the_pick_reads_xg_and_the_projections_do_not(session, world):
    from topscout.projections import live

    pw.add_xg(session, world, range(1, 7), flip=True)
    run = live.refresh(session, CUTOFF - timedelta(hours=2), force=True)
    assert run.params["pick_xg_weight"] == model.PICK_XG_WEIGHT == 0.8
    assert run.params["params"]["xg_weight"] == 0.0  # the projections: as before
    inputs = build_inputs(session, world.season, run.as_of, tuple(run.params["target_rounds"]))
    picked = model.fixture_rates(inputs, model.Params(xg_weight=0.8))
    assert run.params["fixture_rates"] == picked
    assert picked != model.fixture_rates(inputs, model.Params())


def test_idea_8_rates_clubs_by_their_chances(session, world):
    pw.add_xg(session, world, range(1, 7), flip=True)  # the chances say the opposite
    inputs = build_inputs(session, world.season, CUTOFF, (7,))
    strongest = world.clubs[0].id

    def attack(w: float) -> float:
        ratings = model.fit_ratings(list(inputs.fixtures), CUTOFF, model.Params(xg_weight=w),
                                    world.season.id)  # fmt: skip
        return ratings.attack[strongest]

    assert attack(1.0) < attack(0.5) < attack(0.0)


def test_idea_9_credits_chances_that_were_missed(session, world):
    pw.add_xg(session, world, range(1, 7))
    inputs = build_inputs(session, world.season, CUTOFF, (7,))
    unlucky = world.players[(0, 10)].id  # 0.6 xG a match, never scores

    def per_start_attack(v: float) -> float:
        got = by_player(model.project(inputs, model.Params(attack_xg_weight=v)))
        return got[unlucky].components["per_start"][0]

    assert per_start_attack(1.0) > per_start_attack(0.5) > per_start_attack(0.0)
