"""A small synthetic league for projection, backtest and worker tests.

Six clubs of twelve (GK 2, DEF 4, MID 3, FWD 3) play three matches a round, a week
apart; each round's deadline is its first kickoff. The first eleven of every club start
every played match and score by a fixed rule, so a model has something real to learn:
the stronger clubs (lower ids) win at home, and forwards score. Everything is
deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from topscout.core import models as m

SEASON_START = datetime(2026, 8, 7, 18, tzinfo=UTC)
SHAPE = ("GK", "GK", "DEF", "DEF", "DEF", "DEF", "MID", "MID", "MID", "FWD", "FWD", "FWD")
# Starting XI per club: GK 1, DEF 4, MID 3, FWD 3 (the 2nd keeper is on the bench).
STARTERS = (0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11)
CLUBS = 6


def deadline(round_no: int, year: int = 2026) -> datetime:
    return SEASON_START.replace(year=year) + timedelta(days=7 * (round_no - 1))


@dataclass
class World:
    season: m.Season
    rounds: dict[int, m.Round] = field(default_factory=dict)
    clubs: list[m.Club] = field(default_factory=list)
    players: dict[tuple[int, int], m.Player] = field(default_factory=dict)  # (club i, slot)
    fixtures: dict[int, list[m.Fixture]] = field(default_factory=dict)


def pairings(round_no: int) -> list[tuple[int, int]]:
    """Home/away club indexes: a rotating round robin over six clubs."""
    order = list(range(CLUBS))
    k = (round_no - 1) % (CLUBS - 1)
    rest = order[1:]
    rest = rest[k:] + rest[:k]
    ring = [order[0], *rest]
    pairs = [(ring[i], ring[CLUBS - 1 - i]) for i in range(CLUBS // 2)]
    return [(a, b) if round_no % 2 else (b, a) for a, b in pairs]


def score(home: int, away: int) -> tuple[int, int]:
    """Stronger clubs have lower indexes; home adds a goal."""
    return max(0, 3 - home // 2), max(0, 1 + (home - away) // 3)


def points(slot: int, goals_for: int, goals_against: int, started: bool) -> dict[int, int]:
    pos = SHAPE[slot]
    out = {1: 20 if started else 6}  # minutes
    if pos == "FWD" and goals_for and slot == 9:
        out[2] = 40 * goals_for  # the first forward scores them all
    if pos in ("GK", "DEF") and goals_against == 0 and started:
        out[9] = 32
    if pos in ("GK", "DEF") and started:
        out[10] = -8 * goals_against
    if goals_for > goals_against and started:
        out[12] = 18
    return out


def build(
    session,
    *,
    played_rounds: int = 4,
    total_rounds: int = 34,
    slug: str = "2026-27",
    year: int = 2026,
) -> World:
    season = m.Season(slug=slug, name=f"Eredivisie {slug}", year_start=year, provenance="manual")
    session.add(season)
    session.flush()
    world = World(season)
    for n in range(1, total_rounds + 1):
        r = m.Round(
            season_id=season.id,
            number=n,
            name=f"Speelronde {n}",
            deadline_at=deadline(n, year),
            provenance="manual",
        )
        session.add(r)
        world.rounds[n] = r
    for i in range(CLUBS):  # clubs and players carry over between seasons
        club = session.query(m.Club).filter_by(short_name=f"C{i}").one_or_none()
        if club is None:
            club = m.Club(name=f"Club {i}", short_name=f"C{i}", provenance="manual")
            session.add(club)
        world.clubs.append(club)
    session.flush()
    start = SEASON_START.replace(year=year)
    for i, club in enumerate(world.clubs):
        for slot, pos in enumerate(SHAPE):
            p = session.query(m.Player).filter_by(name=f"P{i}-{slot}").one_or_none()
            if p is None:
                p = m.Player(name=f"P{i}-{slot}", provenance="manual")
                session.add(p)
                session.flush()
            world.players[(i, slot)] = p
            # Stronger clubs and starters cost more; prices stay within a 48M squad.
            price = 500_000 + 250_000 * (CLUBS - i) + (1_000_000 if slot in STARTERS else 0)
            session.add(
                m.MarketListing(
                    season_id=season.id,
                    player_id=p.id,
                    club_id=club.id,
                    position=pos,
                    price=price,
                    valid_from=start - timedelta(days=30),
                    provenance="manual",
                )
            )
    for n in range(1, total_rounds + 1):
        world.fixtures[n] = []
        for k, (h, a) in enumerate(pairings(n)):
            kickoff = deadline(n, year) + timedelta(hours=20 * k)
            is_played = n <= played_rounds
            gh, ga = score(h, a)
            f = m.Fixture(
                season_id=season.id,
                round_id=world.rounds[n].id,
                home_club_id=world.clubs[h].id,
                away_club_id=world.clubs[a].id,
                kickoff_at=kickoff,
                status="played" if is_played else "scheduled",
                home_score=gh if is_played else 0,
                away_score=ga if is_played else 0,
                provenance="manual",
            )
            session.add(f)
            world.fixtures[n].append(f)
            session.flush()
            if is_played:
                for club_i, gf, gag in ((h, gh, ga), (a, ga, gh)):
                    add_appearances(session, world, f, club_i, gf, gag)
    session.flush()
    return world


def add_appearances(session, world: World, fixture, club_i: int, gf: int, ga: int) -> None:
    for slot in STARTERS:  # the bench never comes on
        breakdown = points(slot, gf, ga, started=True)
        a = m.Appearance(
            fixture_id=fixture.id,
            player_id=world.players[(club_i, slot)].id,
            club_id=world.clubs[club_i].id,
            minutes=90,
            started=True,
            goals=gf if slot == 9 else 0,
            clean_sheet=ga == 0,
            goals_conceded=ga,
            points_total=sum(breakdown.values()),
            provenance="manual",
        )
        session.add(a)
        session.flush()
        for t, pts in breakdown.items():
            session.add(m.PointsBreakdown(appearance_id=a.id, points_type=t, points=pts))


def add_xg(session, world: World, rounds, *, flip: bool = False) -> None:
    """FotMob rows for played rounds: each side's xG is its score (or, `flip`, the other
    side's); the scorer (slot 9) gets 0.8 xG per goal, the other forward (slot 10, who
    never scores) 0.6 a match, everyone 0.05 xA."""
    index = {c.id: i for i, c in enumerate(world.clubs)}
    for n in rounds:
        for f in world.fixtures[n]:
            hx, ax = (f.away_score, f.home_score) if flip else (f.home_score, f.away_score)
            session.add(m.FixtureXg(fixture_id=f.id, fotmob_match_id=f.id, home_xg=hx,
                                    away_xg=ax, provenance="fotmob"))  # fmt: skip
            for club_id, gf in ((f.home_club_id, f.home_score), (f.away_club_id, f.away_score)):
                for slot in STARTERS:
                    player = world.players[(index[club_id], slot)]
                    session.add(m.AppearanceXg(
                        fixture_id=f.id, club_id=club_id, fotmob_player_id=player.id,
                        name=player.name, player_id=player.id, minutes=90,
                        xg={9: 0.8 * gf, 10: 0.6}.get(slot, 0.0), xa=0.05, provenance="fotmob",
                    ))  # fmt: skip
    session.flush()
