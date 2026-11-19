"""Teams, their committed rosters and the game calendar they live on.

A roster is versioned: a new version only when the 18 actually change (a sync showing a
different squad, the squad picker, a draft commit, a transfer). Re-sending the same 18
creates nothing, which is what keeps Laravel's squad sprawl out by construction.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from engine.pool import Player, Pool
from engine.ruleset import Ruleset, load_ruleset
from topscout.core import jobs
from topscout.core import models as m
from topscout.projections.backtest import market_at
from topscout.projections.pool import run_xp


def next_round(session: Session, now: datetime) -> m.Round | None:
    """The round whose deadline is the next one ahead (the one to pick a lineup for)."""
    return session.scalars(
        select(m.Round).where(m.Round.deadline_at > now).order_by(m.Round.deadline_at).limit(1)
    ).first()


def last_round(session: Session, now: datetime) -> m.Round | None:
    """The most recent round whose deadline has passed."""
    return session.scalars(
        select(m.Round)
        .where(m.Round.deadline_at <= now)
        .order_by(m.Round.deadline_at.desc())
        .limit(1)
    ).first()


def current_season(session: Session, now: datetime) -> m.Season | None:
    rnd = next_round(session, now) or last_round(session, now)
    return session.get(m.Season, rnd.season_id) if rnd else None


def ruleset_for(session: Session, season_id: int) -> Ruleset:
    return load_ruleset(session.get(m.Season, season_id).slug)


def golden_subs_used(
    session: Session, team: m.Team, roster: m.TeamRoster, round_no: int
) -> int | None:
    """Golden subs used in this round's half: what the user said (in this half) or what
    their last sync showed, whichever is more, since within a half they only go up.
    None when neither is known."""
    said = team.golden_subs_used
    if said is not None and team.golden_subs_used_round is not None:
        half = ruleset_for(session, team.season_id).half_for(round_no)
        if not half.contains(team.golden_subs_used_round):
            said = None
    known = [n for n in (said, roster.golden_subs_used) if n is not None]
    return max(known) if known else None


def team_for(session: Session, user_id: int, season_id: int) -> m.Team:
    team = session.scalar(
        select(m.Team).where(m.Team.user_id == user_id, m.Team.season_id == season_id)
    )
    if team is None:
        team = m.Team(user_id=user_id, season_id=season_id)
        session.add(team)
        session.flush()
    return team


def current_roster(session: Session, team_id: int) -> m.TeamRoster | None:
    return session.scalars(
        select(m.TeamRoster)
        .where(m.TeamRoster.team_id == team_id)
        .order_by(m.TeamRoster.created_at.desc(), m.TeamRoster.id.desc())
        .limit(1)
    ).first()


def roster_players(session: Session, roster_id: int) -> list[int]:
    return sorted(
        session.scalars(
            select(m.TeamRosterPlayer.player_id).where(m.TeamRosterPlayer.roster_id == roster_id)
        )
    )


def queue_advice(session: Session, team_id: int) -> None:
    """A fresh recommendation for this team, solved by the worker (`recommend_team`). One
    waiting job a team is enough: the same run and roster give the same answer."""
    args = {"team_id": team_id}
    if not jobs.queued(session, "recommend_team", args):
        jobs.defer(session, "solve", "recommend_team", args, lock=f"team-{team_id}")


def say_golden_subs_used(session: Session, team: m.Team, used: int, rnd: m.Round) -> None:
    """The golden subs the user says are used in this round's half (the web's count, or
    "Ik heb dit gedaan"); a sync showing more still wins (`golden_subs_used`). Raises
    ValueError above the half's allowance."""
    count = ruleset_for(session, team.season_id).half_for(rnd.number).golden_subs.count
    if used > count:
        raise ValueError(f"Je hebt maar {count} gouden wissels per seizoenshelft.")
    team.golden_subs_used = used
    team.golden_subs_used_round = rnd.number
    queue_advice(session, team.id)


def commit_roster(
    session: Session,
    team: m.Team,
    player_ids: Iterable[int],
    *,
    source: str,
    effective_round: int,
    now: datetime,
    sync_id: int | None = None,
    golden_subs_used: int | None = None,
) -> tuple[m.TeamRoster, bool]:
    """The team's roster holding these players: the current one when it already does,
    else a new version. Returns (roster, created). Every way a squad changes (a sync, the
    picker, a screenshot, "Ik heb dit gedaan", the CLI) comes through here, so this is
    where a fresh advice is queued."""
    ids = sorted(set(player_ids))
    current = current_roster(session, team.id)
    queue_advice(session, team.id)
    if current is not None and roster_players(session, current.id) == ids:
        if golden_subs_used is not None and current.golden_subs_used != golden_subs_used:
            current.golden_subs_used = golden_subs_used
        return current, False
    roster = m.TeamRoster(
        user_id=team.user_id,
        team_id=team.id,
        effective_round=effective_round,
        source=source,
        sync_id=sync_id,
        golden_subs_used=golden_subs_used,
        created_at=now,
    )
    session.add(roster)
    session.flush()
    session.add_all(m.TeamRosterPlayer(roster_id=roster.id, player_id=p) for p in ids)
    session.flush()
    return roster, True


def listings_for(
    session: Session, season_id: int, player_ids: Iterable[int], at: datetime
) -> dict[int, m.MarketListing]:
    """Each player's listing at `at`; for a player off the market then, his latest
    listing before it (else his first). A player who left the market keeps his position
    and club, so a roster holding him still solves (he projects 0)."""
    ML = m.MarketListing
    by_player: dict[int, list[m.MarketListing]] = {}
    for row in session.scalars(
        select(ML)
        .where(ML.season_id == season_id, ML.player_id.in_(list(set(player_ids))))
        .order_by(ML.player_id, ML.valid_from, ML.id)
    ):
        by_player.setdefault(row.player_id, []).append(row)
    out = {}
    for pid, rows in by_player.items():
        active = [r for r in rows if r.valid_from <= at and (r.valid_to is None or r.valid_to > at)]
        before = [r for r in rows if r.valid_from <= at]
        out[pid] = (active or before or rows)[-1 if (active or before) else 0]
    return out


def squad_pool(
    session: Session,
    run: m.ProjectionRun,
    rounds: Iterable[int],
    squad: Iterable[int],
    xp: Mapping[tuple[int, int], float | Decimal] | None = None,
) -> tuple[Pool, list[int]]:
    """What the solver sees for a squad: the market at the run's cutoff plus the squad's
    players who left it by then (at their last listing), with the run's xp over `rounds`
    unless `xp` is given. Also returns those gone players: they can go, never come back."""
    rounds = list(rounds)
    market = {p.id: p for p in market_at(session, run.season_id, run.as_of)}
    gone = [p for p in squad if p not in market]
    listings = listings_for(session, run.season_id, gone, run.as_of)
    if missing := [p for p in gone if p not in listings]:
        raise ValueError(f"players without any listing: {missing}")
    players = list(market.values()) + [
        Player(p, listings[p].position, listings[p].club_id, listings[p].price) for p in gone
    ]
    if xp is None:
        xp = run_xp(session, run, rounds)
    return Pool.build(players, rounds, xp), gone
