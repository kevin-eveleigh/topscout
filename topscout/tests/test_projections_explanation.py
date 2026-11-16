"""A projection's explanation: what a run stores reads back as it was written, older
stored shapes read without failing, and what is rebuilt from it is the model's own."""

from __future__ import annotations

from datetime import timedelta

import pytest

from topscout.core import models as m
from topscout.projections import model
from topscout.projections.asof import build_inputs
from topscout.projections.explanation import (
    Basis,
    Explanation,
    LineupNote,
    Match,
    Rates,
    Why,
    match_points,
    predicted,
)

import projection_world as pw

CUTOFF = pw.deadline(7)
NUDGE = model.Params()


def one(**changes) -> Explanation:
    """A midfielder with one match in the round, as the model would write him."""
    rates = Rates(
        n=6.5,
        own={"attack": 9.25, "clean_sheet": None, "conceded": -1.5, "result": 4.0, "base": 20.0},
        prior={"attack": 6.0, "clean_sheet": 0.0, "conceded": -1.0, "result": 3.5, "base": 18.0},
    )
    fields = {
        "matches": (Match(71, 0.81234, 0.07891, 41.26, (1.1234, 0.9, 1.05, 1.2)),),
        "availability": "doubtful",
        "basis": Basis(
            matches=6,
            p_start=0.81234,
            p_sub=0.07891,
            per_start=(8.0, 0.0, -1.2, 3.8, 19.0),
            per_sub=(3.0, 0.0, -0.4, 1.5, 7.0),
            situation=("pos_MID", "price_2-3", "last_S"),
        ),
        "why": Why(
            recent=((66, "S", 1.0), (65, "I", 0.75), (64, "-", 0.5625)),
            prior_season=(4.2, 1.1, 6.0, 30),
            usage_prior=(0.6, 0.15),
            usage_k=2.0,
            decay=0.75,
            totals=(5.9, 1.4, 8.3),
            rate_k=8.0,
            start=rates,
            sub=rates,
        ),
    }
    return Explanation(**{**fields, **changes})


def test_what_a_run_stores_reads_back_as_it_was_written():
    stored = one().stored()
    assert stored["fixtures"] == [
        {"fixture": 71, "p_start": 0.812, "p_sub": 0.079, "pts_start": 41.3,
         "mult": [1.123, 0.9, 1.05, 1.2]}
    ]  # fmt: skip
    assert stored["usage"] == [6, 0.812, 0.079] and stored["availability"] == "doubtful"
    again = Explanation.of(stored)
    assert again.stored() == stored
    assert again.single.factor("result") == 1.2 and again.basis.situation[-1] == "last_S"
    assert again.why.totals == (5.9, 1.4, 8.3) and again.why.start.own["clean_sheet"] is None


def test_only_the_first_round_of_a_run_holds_what_every_round_shares():
    later = one(basis=None, why=None).stored()
    assert set(later) == {"fixtures", "availability"}
    read = Explanation.of(later)
    assert read.basis is None and read.why is None and read.calculation() is None


def test_older_stored_shapes_read_without_failing():
    for row in (None, {}, {"cohort": "A", "legacy": {"base": 11.2}}):  # the Laravel import
        read = Explanation.of(row)
        assert read.matches == () and read.basis is None and read.notes == ()
        assert read.advice() == {"fixtures": []}
    # The first advice rows held bare fixture ids; later ones no factors yet.
    old = Explanation.of_advice({"xp": 31.0, "fixtures": [71, {"id": 72, "p_start": 0.8}]})
    assert [mt.fixture_id for mt in old.matches] == [72]
    assert old.matches[0].factor("attack") is None and old.calculation() is None
    # A partial `why` gives no calculation instead of an error.
    partial = Explanation.of_advice({"fixtures": [{"id": 72}], "why": {"recent": [[5, "S", 1]]}})
    assert partial.why.recent == ((5, "S", 1),) and partial.calculation() is None


def test_the_advice_keeps_a_copy_it_can_read_back():
    noted = one(matches=(Match(71, 1.0, 0.0, 41.26, (1.1, 0.9, 1.05, 1.2),
                               LineupNote.of("confirmed", "starting")),))  # fmt: skip
    entry = Explanation.of(noted.stored()).advice()
    assert set(entry) == {"availability", "lineup", "why", "fixtures"}  # no run bookkeeping
    assert entry["lineup"] == ["confirmed:starting"]
    copy = Explanation.of_advice(entry)
    assert [n.role for n in copy.notes] == ["starting"] and copy.availability == "doubtful"
    assert copy.matches[0].p_start == 1.0 and copy.matches[0].pts_start is None
    assert copy.calculation() == Explanation.of(noted.stored()).calculation()


def test_a_match_scales_every_point_type_but_the_base():
    assert match_points((10.0, 4.0, -2.0, 6.0, 20.0), (1.5, 0.5, 2.0, 1.0)) == 39.0
    assert match_points((10.0, 4.0, -2.0, 6.0, 20.0), ()) == 38.0  # an average match


def test_a_predicted_lineup_moves_the_start_chance_halfway():
    assert predicted(0.5, 0.3, "starting", NUDGE) == pytest.approx((0.7, 0.3))
    ps, pb = predicted(0.9, 0.3, None, NUDGE)  # not in the predicted XI
    assert ps == pytest.approx(0.5) and pb == 0.3
    assert predicted(0.9, 0.3, "starting", NUDGE)[1] == pytest.approx(0.1)  # never past 1


def test_fit_again_follows_what_the_lineup_said():
    basis = one().basis
    pts_sub = basis.pts_sub(Match(71, None, None, 40.0, (1.0, 1.0, 1.0, 1.0)))
    assert pts_sub == pytest.approx(3.0 - 0.4 + 1.5 + 7.0)

    def fit(p_start, p_sub, note):
        return basis.fit(Match(71, p_start, p_sub, 40.0, (1.0, 1.0, 1.0, 1.0), note), NUDGE)

    # Held back by a source: his chances are the run's own for him, not the match's zeros.
    assert fit(0.0, 0.0, None) == pytest.approx(0.81234 * 40.0 + 0.07891 * pts_sub)
    # A confirmed lineup was never scaled by availability: it stands.
    assert fit(0.0, 0.4, LineupNote.of("confirmed", "bench")) == pytest.approx(0.4 * pts_sub)
    ps, pb = predicted(0.81234, 0.07891, "absent", NUDGE)
    assert fit(0.0, 0.0, LineupNote.of("predicted", "absent")) == pytest.approx(
        ps * 40.0 + pb * pts_sub
    )


def test_the_calculation_ends_where_the_page_says():
    calc = one().calculation()
    # (5.9 + 2 x 0.6) / (8.3 + 2), then his sub chance the same way.
    assert calc.raw_start == calc.base_start == round(7.1 / 10.3, 3)
    assert calc.start_chance == 0.812  # the match's own chance, once a run stored it
    attack = calc.per_start[0]
    assert (attack.part, attack.blended) == ("attack", round((9.25 * 6.5 + 8 * 6.0) / 14.5, 2))
    assert attack.value == round(attack.blended * 1.1234, 2)
    assert [r.part for r in calc.per_start] == ["attack", "conceded", "result", "base"]
    assert calc.pts_start == round(sum(r.value for r in calc.per_start), 1)
    assert calc.vs_normal == pytest.approx(calc.pts_start / calc.normal_start - 1)
    assert 0 <= calc.range[0] <= calc.range[1]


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


def test_every_projection_reads_back_and_rebuilds_to_the_models_own_numbers(session):
    world = pw.build(session, played_rounds=6)
    f = world.fixtures[7][0]
    home = next(i for i, c in enumerate(world.clubs) if c.id == f.home_club_id)
    xi = [world.players[(home, s)] for s in pw.STARTERS]
    _lineup(session, f, "predicted", [(p, "starting") for p in xi], CUTOFF - timedelta(days=1))
    params = model.Params(calibration="situations-2024-25.json")
    inputs = build_inputs(session, world.season, CUTOFF - timedelta(hours=2), (7, 8))
    checked = noted = 0
    for p in model.project(inputs, params):
        read = Explanation.of(p.components)
        assert read.stored() == p.components  # nothing lost, nothing rounded twice
        noted += bool(read.notes)
        if p.round_number != 7 or read.single is None:
            continue
        calc = Explanation.of_advice(read.advice()).calculation()
        # The chances before lineups and availability, and the points for a start.
        assert calc.base_start == pytest.approx(read.basis.p_start, abs=2e-3)
        assert calc.base_sub == pytest.approx(read.basis.p_sub, abs=2e-3)
        assert calc.pts_start == pytest.approx(read.single.pts_start, abs=0.2)
        assert calc.pts_sub == pytest.approx(read.basis.pts_sub(read.single), abs=0.2)
        # Nobody is held back here, so fit again is the projection itself (as close as
        # what is stored allows: chances to 3 decimals, points per start to 1).
        assert read.basis.fit(read.single, params) == pytest.approx(p.xp, abs=0.1)
        checked += 1
    assert checked > 50 and noted > 10
