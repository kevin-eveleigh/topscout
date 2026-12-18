"""The weekly rebuild (slice 8, round mode; docs/designs/weekly-draft.md): the base 18,
the solve, changes and reasons, choices, the checklist, adopting, costs on tap.

The synthetic league's first half has free rounds 1-4, so round 4 stands in for rounds
18-22: the rules are the half's, not the round numbers'.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta

import pytest
from sqlalchemy import select

from engine.draft import DraftModel, DraftProblem
from topscout.coach import rebuild, round_selection, selection, teams
from topscout.core import models as m

import coach_world as cw
import projection_world as pw

ROUND = 4


def base_ids(world) -> list[int]:
    """The coach world's 18 with four players from weaker clubs: within
    the 48M budget, as every real start is (Scorito drops a player whose price rises, D13),
    and at most 4 per club."""
    ids = cw.squad_ids(world)
    for i, key in ((0, (5, 1)), (1, (4, 0)), (8, (3, 6)), (9, (5, 6))):
        ids[i] = world.players[key].id
    return ids


@pytest.fixture(autouse=True)
def _fresh_caches():
    rebuild.clear_caches()
    yield
    rebuild.clear_caches()


@pytest.fixture
def setup(session):
    world = cw.build(session, played_rounds=3, next_round=ROUND)
    user = cw.user(session)
    # The squad was in before round 3's deadline: that roster is the base (R3).
    selection.set_squad(session, user.id, base_ids(world), pw.deadline(3) - timedelta(hours=2))
    _, now = cw.run_before(session, world, ROUND)
    team = teams.team_for(session, user.id, world.season.id)
    return world, user, team, now


def p(world, club, slot):
    return world.players[(club, slot)].id


def ctx_of(session, world, team, now):
    return rebuild.context(session, team, world.rounds[ROUND], now)


def view(session, world, team, now):
    return rebuild.view(session, team, world.rounds[ROUND], now)


def leave_market(session, world, pid, now):
    listing = session.scalar(select(m.MarketListing).where(m.MarketListing.player_id == pid))
    listing.valid_to = now - timedelta(hours=1)
    session.flush()


def reprice(session, world, pid, price, at):
    """Scorito's winter repricing for one player: a new listing from `at`."""
    old = session.scalar(
        select(m.MarketListing).where(
            m.MarketListing.player_id == pid, m.MarketListing.valid_to.is_(None)
        )
    )
    old.valid_to = at
    session.add(
        m.MarketListing(
            season_id=old.season_id, player_id=pid, club_id=old.club_id, position=old.position,
            price=price, valid_from=at, provenance="manual",
        )
    )  # fmt: skip
    session.flush()


# --- which round, the base -------------------------------------------------------------------


def test_only_free_rounds_have_a_rebuild(session, setup):
    world, *_ = setup
    rules = teams.ruleset_for(session, world.season.id)
    assert rebuild.is_free(rules, 4) and rebuild.is_free(rules, 1)
    assert not rebuild.is_free(rules, 5) and not rebuild.is_free(rules, 17)


def test_the_best_18_against_the_base(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    assert v["state"] == "ready" and not v["stale"] and not v["broken"]
    assert v["base"] == {
        "round": 3, "known": True, "corrected": False, "emptied": False, "risen": [],
    }  # fmt: skip
    assert len(v["players"]) == 18
    assert sum(s["role"] == "xi" for s in v["players"]) == 11
    assert sum(s["captain"] for s in v["players"]) == 1
    squad = {s["player_id"] for s in v["players"]}
    base = set(base_ids(world))
    assert v["summary"]["changes"] == len(squad - base) == len(v["changes"])
    assert v["summary"]["cost"] <= v["summary"]["budget"] == 48_000_000
    assert v["summary"]["gain"] is not None and v["summary"]["gain"] >= 0
    # Cheapest first, so the money left never drops below zero (W13).
    money = v["checklist"]["money_start"]
    for step in v["checklist"]["steps"]:
        money -= step["net"]
        assert money >= 0 and step["money_after"] == money
    nets = [c["net"] for c in v["changes"]]
    assert nets == sorted(nets)
    # Every change is within one position and has a reason.
    for c in v["changes"]:
        assert c["out"]["position"] == c["in"]["position"]
        assert c["reason"]["text"]


def test_adopting_does_not_move_the_base(session, setup):
    """R3: the base is the roster at the previous deadline, not the newest one."""
    world, _, team, now = setup
    before = view(session, world, team, now)
    ctx = ctx_of(session, world, team, now)
    squad = [s["player_id"] for s in before["players"]]
    rebuild.adopt(ctx, before["revision"], squad, lambda: now)
    after = view(session, world, team, now)
    assert after["base"]["round"] == 3
    assert [(c["out"], c["in"]) for c in after["changes"]] == [
        (c["out"], c["in"]) for c in before["changes"]
    ]


def test_aanpassen_replaces_the_base(session, setup):
    world, user, team, now = setup
    other = base_ids(world)
    other[-1] = p(world, 5, 11)  # another forward
    roster, _ = selection.set_squad(session, user.id, other, now)
    ctx = ctx_of(session, world, team, now)
    rebuild.set_base(ctx, roster.id)
    v = view(session, world, team, now)
    assert v["base"]["corrected"]
    assert rebuild.context(session, team, world.rounds[ROUND], now).base == sorted(other)


def test_no_base_means_eighteen_buys(session, setup):
    world, _, team, now = setup
    session.query(m.TeamRoster).filter(m.TeamRoster.team_id == team.id).update(
        {"created_at": now - timedelta(hours=1)}
    )
    session.flush()
    v = view(session, world, team, now)
    assert not v["base"]["known"]
    assert len(v["changes"]) == 18 and all(c["out"] is None for c in v["changes"])
    assert v["summary"]["gain"] is None


# --- players who left, prices that rose (R2, R12, W17) ------------------------------------------


def test_a_departed_player_is_always_sold(session, setup):
    world, _, team, now = setup
    gone = p(world, 4, 9)  # a forward of the base
    leave_market(session, world, gone, now)
    _, now = cw.run_before(session, world, ROUND, hours=24)
    v = view(session, world, team, now)
    assert gone not in {s["player_id"] for s in v["players"]}
    row = next(c for c in v["changes"] if c["out"] and c["out"]["player_id"] == gone)
    assert row["reason"]["kind"] == "departed"
    assert row["reason"]["text"].endswith("niet meer in de Eredivisie")


def test_a_carried_choice_on_a_departed_player_drops_off(session, setup):
    world, _, team, now = setup
    gone = p(world, 4, 9)
    team.rebuild_choices = {str(gone): {"c": "lock", "round": 3}}
    leave_market(session, world, gone, now)
    _, now = cw.run_before(session, world, ROUND, hours=24)
    v = view(session, world, team, now)
    assert v["state"] == "ready" and not v["broken"] and len(v["players"]) == 18
    assert v["choices"] == []
    assert any("speelt niet meer in de Eredivisie" in n for n in v["notes"])
    assert team.rebuild_choices == {}


def test_a_risen_player_is_a_buy_and_the_money_starts_without_him(session, setup):
    world, _, team, now = setup
    risen = p(world, 0, 9)  # the best forward: worth keeping at the old price
    old = session.scalar(select(m.MarketListing.price).where(m.MarketListing.player_id == risen))
    reprice(session, world, risen, old + 500_000, pw.deadline(3) + timedelta(hours=1))
    _, now = cw.run_before(session, world, ROUND, hours=24)
    ctx = ctx_of(session, world, team, now)
    assert ctx.risen == {risen: (old, old + 500_000)}
    assert risen not in ctx.kept and len(ctx.kept) == 17
    v = view(session, world, team, now)
    assert v["base"]["risen"][0]["player_id"] == risen
    kept_cost = sum(ctx.price(q) for q in ctx.kept)
    assert v["checklist"]["money_start"] == 48_000_000 - kept_cost
    buys = [c for c in v["changes"] if c["out"] is None]
    assert len(buys) == 1 and buys[0]["in"]["position"] == "FWD"
    assert buys[0]["reason"]["kind"] == "risen"
    assert buys[0]["reason"]["text"].startswith("Prijs gestegen:")


# --- the solve: owned first, broken rules, the stored draft ---------------------------------------


def test_equal_players_you_hold_are_kept(session, setup):
    """W4: no pointless swaps; the solver keeps a held player over an equal one."""
    world, _, team, now = setup
    ctx = ctx_of(session, world, team, now)
    got = rebuild.solve(ctx)
    plain = DraftModel(DraftProblem(ctx.pool, ctx.rules, ctx.budget, excludes=ctx.gone)).solve()
    assert got.solution.units == plain.units
    assert len(set(got.solution.squad) & set(ctx.base)) >= len(set(plain.squad) & set(ctx.base))


def test_choices_that_break_a_rule_name_the_players(session, setup):
    world, _, team, now = setup
    first = view(session, world, team, now)
    five = [p(world, 1, s) for s in (0, 2, 3, 6, 9)]  # five of club 1
    team.rebuild_choices = {str(q): {"c": "lock", "round": ROUND} for q in five}
    v = view(session, world, team, now)
    assert v["broken"] and "Maximaal 4 per club" in v["broken"][0]["message"]
    assert set(v["broken"][0]["players"]) == set(five)
    # The last good team stays on the pitch.
    assert {s["player_id"] for s in v["players"]} == {s["player_id"] for s in first["players"]}


def test_a_failed_solve_shows_the_stored_draft(session, setup, monkeypatch):
    world, _, team, now = setup
    first = view(session, world, team, now)
    rebuild.clear_caches()
    monkeypatch.setattr(rebuild, "solve", lambda ctx, *a, **k: rebuild.Solved(None, None, "error"))
    v = view(session, world, team, now)
    assert v["stale"]
    assert {s["player_id"] for s in v["players"]} == {s["player_id"] for s in first["players"]}


def test_a_provisional_half_says_so(session, setup, monkeypatch):
    world, _, team, now = setup
    rules = teams.ruleset_for(session, world.season.id)
    halves = (dataclasses.replace(rules.halves[0], status="provisional"), *rules.halves[1:])
    monkeypatch.setattr(
        rebuild.teams, "ruleset_for", lambda s, sid: dataclasses.replace(rules, halves=halves)
    )
    assert view(session, world, team, now)["provisional"]


# --- choices, hand picks, costs on tap -----------------------------------------------------------


def test_nooit_kiezen_moves_a_player_out_and_costs_what_it_says(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    star = max(v["players"], key=lambda s: s["xp"])["player_id"]
    ctx = ctx_of(session, world, team, now)
    cost = rebuild.cost(ctx, star)
    assert cost["in_free"] and cost["include"]["points"] == 0
    assert cost["exclude"]["status"] == "ok" and cost["exclude"]["points"] >= 0
    assert any(s["coming"] for s in cost["exclude"]["swap"])

    rebuild.set_choice(ctx, star, "block", v["revision"])
    after = view(session, world, team, now)
    assert star not in {s["player_id"] for s in after["players"]}
    before_pts = v["summary"]["expected"]
    assert round(before_pts - after["summary"]["expected"]) == cost["exclude"]["points"]
    assert after["choices"][0]["choice"] == "block"


def test_the_cost_is_cached_per_choices(session, setup, monkeypatch):
    world, _, team, now = setup
    v = view(session, world, team, now)
    star = v["players"][0]["player_id"]
    ctx = ctx_of(session, world, team, now)
    first = rebuild.cost(ctx, star)
    calls = []
    real = rebuild.decision_cost
    monkeypatch.setattr(rebuild, "decision_cost", lambda *a, **k: calls.append(1) or real(*a, **k))
    assert rebuild.cost(ctx, star) == first and calls == []


def test_a_hand_pick_swaps_literally_at_the_listed_cost(session, setup):
    """R5: the pick in, the tapped player out, and the cost shown is the cost you get."""
    world, _, team, now = setup
    v = view(session, world, team, now)
    tapped = next(s for s in v["players"] if s["position"] == "FWD")["player_id"]
    ctx = ctx_of(session, world, team, now)
    options = rebuild.candidates(ctx, tapped)
    assert 1 <= len(options) <= rebuild.CANDIDATES
    pick = options[-1]
    rebuild.hand_pick(ctx, tapped, pick["player_id"], v["revision"])
    after = view(session, world, team, now)
    squad = {s["player_id"] for s in after["players"]}
    assert pick["player_id"] in squad and tapped not in squad
    assert round(v["summary"]["expected"] - after["summary"]["expected"]) == pick["points"]
    kinds = {c["player"]["player_id"]: (c["choice"], c["hand_pick_for"]) for c in after["choices"]}
    assert kinds == {pick["player_id"]: ("lock", tapped), tapped: ("block", None)}


def test_choices_carry_over_to_the_next_round(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    star = v["players"][0]["player_id"]
    rebuild.set_choice(ctx_of(session, world, team, now), star, "lock", v["revision"])
    assert team.rebuild_choices[str(star)] == {"c": "lock", "round": ROUND}


# --- writes: revisions, ticks, adopting (R9, R10, R11) ------------------------------------------


def test_a_stale_write_is_refused(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    ctx = ctx_of(session, world, team, now)
    star = v["players"][0]["player_id"]
    rebuild.set_choice(ctx, star, "lock", v["revision"])
    with pytest.raises(rebuild.Stale):
        rebuild.set_choice(ctx, star, "free", v["revision"])
    step = v["checklist"]["steps"][0]
    with pytest.raises(rebuild.Stale):
        rebuild.tick(ctx, step["out"]["player_id"], step["in"]["player_id"], True, v["revision"])
    with pytest.raises(rebuild.Stale):
        rebuild.adopt(ctx, v["revision"], [s["player_id"] for s in v["players"]], lambda: now)


def test_ticks_survive_and_count_from_what_is_done(session, setup):
    """R9: A->B done, then a proposal with A->C gives B->C; back to A gives B->A."""
    world, _, team, now = setup
    v = view(session, world, team, now)
    row = v["checklist"]["steps"][0]
    a, c = row["out"]["player_id"], row["in"]["player_id"]
    pos = row["in"]["position"]
    ctx = ctx_of(session, world, team, now)
    squad = {s["player_id"] for s in v["players"]}
    b = next(
        q.id for q in ctx.pool.players
        if q.position == pos and q.id not in squad and q.id not in ctx.base
    )  # fmt: skip
    rebuild.tick(ctx, a, b, True, v["revision"])
    v2 = view(session, world, team, now)
    assert v2["checklist"]["steps"][0]["done"]
    assert v2["checklist"]["done"] == 1
    outs, ins = open_sides(v2, pos)
    assert b in outs and a not in outs and c in ins  # "B -> C", never "A -> C"

    # Back to A: Altijd kiezen on A, and the open steps bring him back for B.
    ctx = ctx_of(session, world, team, now)
    rebuild.set_choice(ctx, a, "lock", v2["revision"])
    v3 = view(session, world, team, now)
    outs, ins = open_sides(v3, pos)
    assert b in outs and a in ins


def open_sides(v, pos):
    steps = [s for s in v["checklist"]["steps"] if not s["done"] and s["in"]["position"] == pos]
    return {s["out"]["player_id"] for s in steps if s["out"]}, {s["in"]["player_id"] for s in steps}


def test_adopting_makes_the_draft_the_squad(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    squad = [s["player_id"] for s in v["players"]]
    ctx = ctx_of(session, world, team, now)
    roster = rebuild.adopt(ctx, v["revision"], squad, lambda: now)
    assert roster.source == "draft_commit"
    assert teams.roster_players(session, teams.current_roster(session, team.id).id) == sorted(squad)
    after = view(session, world, team, now)
    assert after["adopted"]["squad"] == sorted(squad) and after["banner"] is None
    assert after["revision"] == v["revision"] + 1


def test_adopting_a_changed_proposal_is_refused(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    squad = [*(s["player_id"] for s in v["players"][:-1]), p(world, 5, 11)]
    with pytest.raises(rebuild.Stale):
        rebuild.adopt(ctx_of(session, world, team, now), v["revision"], squad, lambda: now)


def test_a_late_adopt_is_refused(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    squad = [s["player_id"] for s in v["players"]]
    late = world.rounds[ROUND].deadline_at + timedelta(minutes=1)
    with pytest.raises(rebuild.Refused, match="deadline"):  # the deadline passed during the solve
        rebuild.adopt(ctx_of(session, world, team, now), v["revision"], squad, lambda: late)


def test_a_newer_best_18_after_adopting_is_a_banner(session, setup):
    """W9: the adopted 18 stays; the difference shows, never a silent change."""
    world, _, team, now = setup
    v = view(session, world, team, now)
    squad = [s["player_id"] for s in v["players"]]
    ctx = ctx_of(session, world, team, now)
    rebuild.adopt(ctx, v["revision"], squad, lambda: now)
    star = max(v["players"], key=lambda s: s["xp"])["player_id"]
    ctx = ctx_of(session, world, team, now)
    rebuild.set_choice(ctx, star, "block", v["revision"] + 1)
    after = view(session, world, team, now)
    assert {s["player_id"] for s in after["players"]} == set(squad)  # still the adopted 18
    banner = after["banner"]
    assert banner and banner["changes"] and star not in banner["squad"]
    assert banner["gain"] <= 0


def lineup_of(ids):
    return {q: ("xi" if i < 11 else "bench" if i < 15 else "tribune") for i, q in enumerate(ids)}


def test_adopting_clears_an_entered_lineup_with_a_sold_player(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    sold = next(c["out"]["player_id"] for c in v["changes"] if c["out"])
    rnd = world.rounds[ROUND]
    base = base_ids(world)
    fielded = {
        q: ("xi" if i < 11 else "bench" if i < 15 else "tribune") for i, q in enumerate(base)
    }
    round_selection.entered(session, team, rnd, fielded, sold, {"home": 1, "away": 0}, now)
    rebuild.adopt(
        ctx_of(session, world, team, now), v["revision"], [s["player_id"] for s in v["players"]],
        lambda: now,
    )  # fmt: skip
    sel = round_selection.of(session, team.id, rnd.id)
    assert round_selection.roles(session, sel) == {} and sel.captain_player_id is None
    assert sel.prediction == {"home": 1, "away": 0}
    assert not round_selection.counts_for_captain(sel)
    assert view(session, world, team, now)["lineup_cleared"]


def test_adopting_keeps_a_lineup_of_kept_players(session, setup):
    world, _, team, now = setup
    base = base_ids(world)
    team.rebuild_choices = {str(q): {"c": "lock", "round": ROUND} for q in base}
    v = view(session, world, team, now)
    assert {s["player_id"] for s in v["players"]} == set(base)  # nothing changes
    rnd = world.rounds[ROUND]
    fielded = {
        q: ("xi" if i < 11 else "bench" if i < 15 else "tribune") for i, q in enumerate(base)
    }
    round_selection.entered(session, team, rnd, fielded, base[10], None, now)
    rebuild.adopt(ctx_of(session, world, team, now), v["revision"], base, lambda: now)
    sel = round_selection.of(session, team.id, rnd.id)
    assert round_selection.roles(session, sel) == fielded and sel.captain_player_id == base[10]
    assert not view(session, world, team, now)["lineup_cleared"]


def test_squad_changed_leaves_kept_players_alone(session, setup):
    world, _, team, now = setup
    rnd = world.rounds[ROUND]
    base = base_ids(world)
    fielded = {
        q: ("xi" if i < 11 else "bench" if i < 15 else "tribune") for i, q in enumerate(base)
    }
    round_selection.entered(session, team, rnd, fielded, base[10], None, now)
    assert not round_selection.squad_changed(session, team, rnd, base, now)
    sel = round_selection.of(session, team.id, rnd.id)
    assert round_selection.roles(session, sel) == fielded and sel.captain_player_id == base[10]


def test_a_kept_injured_player_carries_his_status(session, setup):
    """R13: a locked player who is out shows it on his shirt."""
    world, _, team, now = setup
    v = view(session, world, team, now)
    star = max(v["players"], key=lambda s: s["xp"])["player_id"]
    session.add(m.AvailabilityState(player_id=star, status="out", reason="injury",
                                    expected_return=None, changed_at=now))  # fmt: skip
    team.rebuild_choices = {str(star): {"c": "lock", "round": ROUND}}
    session.flush()
    after = view(session, world, team, now)
    shirt = next(s for s in after["players"] if s["player_id"] == star)
    assert shirt["availability"]["status"] == "out" and shirt["choice"] == "lock"


# --- the winter break, price rises, the match pick, Eruit / Erin (W22, W23, W26, W27) ----------


def test_the_half_s_new_prices_count_from_the_previous_deadline_itself(session, setup):
    """W8: the first free round waits for Scorito's repricing. Scorito opens the half at
    the previous round's deadline, so prices dated exactly then are the new ones."""
    world, _, _, _ = setup
    rnd, prev = world.rounds[ROUND], world.rounds[ROUND - 1]
    half = dataclasses.replace(
        teams.ruleset_for(session, rnd.season_id).half_for(ROUND), free_rounds=(ROUND, ROUND)
    )
    assert not rebuild.prices_in(session, rnd, half, prev)
    ids = session.scalars(
        select(m.MarketListing.id)
        .where(m.MarketListing.season_id == rnd.season_id)
        .limit(rebuild.PRICES_IN_MIN)
    ).all()
    assert len(ids) == rebuild.PRICES_IN_MIN
    for listing in session.scalars(select(m.MarketListing).where(m.MarketListing.id.in_(ids))):
        listing.valid_from = prev.deadline_at
    session.flush()
    assert rebuild.prices_in(session, rnd, half, prev)


def test_the_first_free_round_starts_empty(session, setup, monkeypatch):
    """W22: Scorito empties every team at the break: all 18 are buys from the full budget,
    the old 18 only marks who comes back ("weer")."""
    world, _, team, now = setup
    monkeypatch.setattr(rebuild, "is_emptied", lambda half, n: n == ROUND)
    ctx = ctx_of(session, world, team, now)
    assert ctx.emptied and ctx.kept == [] and ctx.risen == {} and ctx.done == []
    v = view(session, world, team, now)
    assert v["base"]["emptied"] and v["base"]["known"]
    assert len(v["changes"]) == 18 and all(c["out"] is None for c in v["changes"])
    assert all(c["reason"] == {"kind": "buy", "text": None} for c in v["changes"])
    base = set(base_ids(world))
    assert {c["in"]["player_id"] for c in v["changes"] if c["again"]} == {
        s["player_id"] for s in v["players"] if s["player_id"] in base
    }
    assert v["checklist"]["money_start"] == 48_000_000 and v["checklist"]["total"] == 18


def test_a_risen_player_bought_back_keeps_his_own_row(session, setup):
    """W23: a player Scorito dropped and the rebuild buys back pairs with himself, even when
    a cheaper buy of the same position comes first."""
    world, _, team, now = setup
    risen = [p(world, 0, 9), p(world, 1, 9)]  # two forwards of the base
    for q in risen:
        old = session.scalar(
            select(m.MarketListing.price).where(
                m.MarketListing.player_id == q, m.MarketListing.valid_to.is_(None)
            )
        )
        reprice(session, world, q, old + 250_000, pw.deadline(3) + timedelta(hours=1))
    team.rebuild_choices = {str(risen[0]): {"c": "lock", "round": ROUND}}
    _, now = cw.run_before(session, world, ROUND, hours=24)
    v = view(session, world, team, now)
    back = next(c for c in v["changes"] if c["in"] and c["in"]["player_id"] == risen[0])
    assert back["out"] is None and back["dropped"]["player_id"] == risen[0]
    assert back["reason"]["kind"] == "risen"
    dropped = [c["dropped"]["player_id"] for c in v["changes"] if c["dropped"]]
    assert sorted(dropped) == sorted(risen)


def test_the_match_pick_comes_from_the_rebuild_run(session, setup):
    """W27: the Wedstrijd van de week without an advice for the old 18."""
    from topscout.coach import labels, recommend

    world, _, team, now = setup
    v = view(session, world, team, now)
    ctx = ctx_of(session, world, team, now)
    want = labels.prediction(session, recommend.prediction_for(session, ctx.rnd, ctx.run))
    assert v["prediction"] == want


def adopted(session, world, team, now):
    v = view(session, world, team, now)
    squad = [s["player_id"] for s in v["players"]]
    rebuild.adopt(ctx_of(session, world, team, now), v["revision"], squad, lambda: now)
    return view(session, world, team, now)


def test_eruit_erin_needs_an_adopted_18(session, setup):
    world, _, team, now = setup
    v = view(session, world, team, now)
    out = v["players"][0]["player_id"]
    with pytest.raises(rebuild.Refused, match="Neem eerst"):
        rebuild.swap_options(ctx_of(session, world, team, now), out)


def test_eruit_erin_saves_the_squad_without_a_banner(session, setup):
    """W26: one out, one in; the squad is saved (source manual) and the adopted 18 follows;
    the edit itself is no "Nieuw voorstel"."""
    world, _, team, now = setup
    v = adopted(session, world, team, now)
    squad = v["adopted"]["squad"]
    out = next(s for s in v["players"] if s["role"] == "xi" and s["position"] == "FWD")
    options = rebuild.swap_options(ctx_of(session, world, team, now), out["player_id"])
    assert options and all(o["position"] == "FWD" and o["player_id"] not in squad for o in options)
    xps = [o["xp"] for o in options]
    assert xps == sorted(xps, reverse=True)
    for o in options:
        assert o["fits"] == (o["why_not"] is None)
    inn = next(o for o in options if o["fits"])["player_id"]
    roster = rebuild.swap(
        ctx_of(session, world, team, now), out["player_id"], inn, v["revision"], lambda: now
    )
    assert roster.source == "manual"
    now_squad = sorted((set(squad) - {out["player_id"]}) | {inn})
    assert teams.roster_players(session, teams.current_roster(session, team.id).id) == now_squad
    after = view(session, world, team, now)
    assert after["adopted"]["squad"] == now_squad and after["banner"] is None
    assert {s["player_id"] for s in after["players"]} == set(now_squad)


def test_eruit_erin_refuses_what_does_not_fit(session, setup):
    world, _, team, now = setup
    v = adopted(session, world, team, now)
    fwd = next(s for s in v["players"] if s["position"] == "FWD")["player_id"]
    gk_out = next(
        o for o in world.players.values() if o.id not in v["adopted"]["squad"]
        and session.scalar(select(m.MarketListing.position).where(
            m.MarketListing.player_id == o.id)) == "GK"
    )  # fmt: skip
    with pytest.raises(rebuild.Refused, match="past niet"):
        rebuild.swap(ctx_of(session, world, team, now), fwd, gk_out.id, v["revision"], lambda: now)
    late = world.rounds[ROUND].deadline_at + timedelta(minutes=1)
    with pytest.raises(rebuild.Refused, match="deadline"):
        rebuild.swap(ctx_of(session, world, team, now), fwd, gk_out.id, v["revision"], lambda: late)
