"""The projection world plus what the co-coach needs: Scorito contract ids on every
listing, a live run for the next round, a user with a team, and sync payloads shaped
like the bookmarklet's."""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import update

from topscout.core import auth
from topscout.core import models as m
from topscout.projections import live

import projection_world as pw

# (club index, slot) per position: GK 2, DEF 5, MID 6, FWD 5 (clubs aren't checked on sync).
SQUAD = [
    *[(0, 0), (1, 0)],
    *[(0, 2), (0, 3), (1, 2), (1, 3), (2, 2)],
    *[(0, 6), (0, 7), (1, 6), (1, 7), (2, 6), (2, 7)],
    *[(0, 9), (1, 9), (2, 9), (3, 9), (4, 9)],
]
CONTRACT_OFFSET = 900_000


def contract(player_id: int) -> int:
    return CONTRACT_OFFSET + player_id


def build(session, *, played_rounds: int = 4, next_round: int = 5):
    world = pw.build(session, played_rounds=played_rounds)
    session.execute(
        update(m.MarketListing).values(
            scorito_contract_id=CONTRACT_OFFSET + m.MarketListing.player_id
        )
    )
    for n, r in world.rounds.items():
        r.scorito_market_round_id = 5000 + n
    session.flush()
    return world


def run_before(session, world, round_no: int, hours: float = 48):
    """A live run as of `hours` before the round's deadline."""
    live._checked.clear()
    now = pw.deadline(round_no) - timedelta(hours=hours)
    run = live.refresh(session, now, force=True)
    assert run is not None
    return run, now


def user(session, email: str = "vriend@example.nl", *, owner: bool = False) -> m.AppUser:
    return auth.create_user(session, email, owner=owner)


def leave_market(session, world, at) -> list[int]:
    """Club 0's scorer, a defender and a midfielder leave the market at `at`. Over rounds
    6-17 replacing the scorer alone gains less than the 250 of an unused golden sub; with
    three gone, swapping clearly pays."""
    ids = [world.players[k].id for k in ((0, 9), (0, 2), (0, 6))]
    session.execute(
        update(m.MarketListing).where(m.MarketListing.player_id.in_(ids)).values(valid_to=at)
    )
    session.flush()
    return ids


def squad_ids(world) -> list[int]:
    return [world.players[k].id for k in SQUAD]


def payload(world, round_no: int, *, xi=None, captain=None, formation="4-3-3", prediction=None):
    """A bookmarklet payload: roles as Scorito's type codes (7 = XI, 8 = bench, 9 =
    tribune, made up: the parser derives them from the 11/4/3 counts)."""
    ids = squad_ids(world)
    xi = xi or [ids[0], *ids[2:6], *ids[7:10], *ids[13:16]]  # 1 GK, 4 DEF, 3 MID, 3 FWD
    rest = [p for p in ids if p not in xi]
    bench, tribune = rest[:4], rest[4:]
    code = {**dict.fromkeys(xi, 7), **dict.fromkeys(bench, 8), **dict.fromkeys(tribune, 9)}
    return {
        "format": "topscout-sync",
        "version": 1,
        "roundOrder": round_no,
        "team": {"selectedTeamPlayerEnrichedIds": [contract(p) for p in ids]},
        "week": {
            "marketRoundId": 5000 + round_no,
            "players": [{"teamPlayerEnrichedId": contract(p), "type": code[p]} for p in ids],
            "formation": formation,
            "captainTeamPlayerEnrichedId": contract(captain or xi[-1]),
        },
        "prediction": prediction,
        "at": "2026-09-05T10:00:00Z",
    }
