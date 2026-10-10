"""The as-of data layer: everything a projection may see, as it stood at a cutoff.

`build_inputs` is the only way projections read the database. It returns plain frozen
rows, so the model itself is a pure function and a backtest fold can only use what was
observed before its deadline (design: "Point-in-time"; `docs/leakage-audit.md`):

- market listings by `valid_from` / `valid_to` (the pool, prices, clubs, positions);
- results and appearances only from matches that kicked off before the cutoff and are
  marked played (a scheduled fixture's score columns are placeholders);
- availability signals and lineups by `observed_at`;
- odds by `fetched_at`, season-stat snapshots by `as_of`.

Known limitations, shared with the legacy backtests: a fixture's round and kickoff have
no history (a match rescheduled after the cutoff shows its later date), and legacy
listings carry the player's current position. Target-round fixtures come from today's
schedule for that reason; their results are never read.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime

from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.core.availability import NO_LONGER_LISTED
from topscout.ingest.parsers.availability import normalize
from topscout.ingest.parsers.odds import TEAMS as ODDS_TEAMS

# Scorito's points types, grouped by what a fixture changes (checked against the events
# on 15,088 legacy appearances: type 2 tracks goals, 4 assists, 9 clean sheets, ...).
COMPONENTS: dict[str, tuple[int, ...]] = {
    "attack": (2, 3, 4, 14),  # goals, (a goal-related bonus), assists, penalties scored
    "clean_sheet": (8, 9),  # penalty saves, clean sheet
    "conceded": (10,),  # goals conceded (negative)
    "result": (12,),  # 18 for a win
    "base": (1, 5, 6, 7, 11, 13),  # minutes, cards, missed penalties, own goals, other
}
_COMPONENT_OF = {t: c for c, types in COMPONENTS.items() for t in types}


@dataclass(frozen=True)
class Listing:
    player_id: int
    club_id: int
    position: str
    price: int
    # When his current spell at this club began: the first of his consecutive listings
    # there (a winter transfer starts a new spell).
    club_since: datetime


@dataclass(frozen=True)
class FixtureRow:
    id: int
    season_id: int
    round_number: int | None
    kickoff_at: datetime
    home_club_id: int
    away_club_id: int
    # Only for matches played before the cutoff; None otherwise.
    home_score: int | None
    away_score: int | None
    # FotMob's expected goals, only for matches played before the cutoff (ideas 8, 9).
    home_xg: float | None = None
    away_xg: float | None = None

    @property
    def played(self) -> bool:
        return self.home_score is not None


@dataclass(frozen=True)
class AppearanceRow:
    fixture_id: int
    season_id: int
    kickoff_at: datetime
    player_id: int
    club_id: int
    minutes: int
    started: bool
    points: int
    # Points per component (see COMPONENTS); empty when Scorito gave no breakdown.
    components: tuple[tuple[str, int], ...]
    # FotMob's expected goals and assists; None where FotMob has no row for him.
    xg: float | None = None
    xa: float | None = None


@dataclass(frozen=True)
class Signal:
    player_id: int
    source: str
    status: str
    play_probability: float | None
    expected_return: date | None
    observed_at: datetime
    listed: bool = True  # False: the source stopped listing him (core.availability)


@dataclass(frozen=True)
class LineupEntry:
    fixture_id: int
    source: str
    kind: str
    observed_at: datetime
    player_id: int
    role: str  # starting | bench


@dataclass(frozen=True)
class OddsRow:
    fixture_id: int
    bookmaker: str | None
    market_type: str
    selection: str
    # h2h selections are team names; resolved here to home | away | draw (None: unknown).
    side: str | None
    line: float | None
    decimal_odds: float
    fetched_at: datetime


@dataclass(frozen=True)
class FoldInputs:
    season_slug: str
    season_id: int
    prior_season_id: int | None
    as_of: datetime
    target_rounds: tuple[int, ...]
    listings: tuple[Listing, ...]
    # This season's full schedule plus the prior season's played matches.
    fixtures: tuple[FixtureRow, ...]
    appearances: tuple[AppearanceRow, ...]
    signals: tuple[Signal, ...]
    # The latest lineup version per (fixture, source) observed before the cutoff.
    lineups: tuple[LineupEntry, ...]
    odds: tuple[OddsRow, ...]
    club_stats: tuple[tuple[int, str, datetime], ...]  # (club, source, as_of)

    def summary(self) -> dict[str, int | str]:
        return {
            "as_of": self.as_of.isoformat(),
            "listings": len(self.listings),
            "fixtures_played": sum(f.played for f in self.fixtures),
            "fixtures_xg": sum(f.home_xg is not None for f in self.fixtures),
            "appearances": len(self.appearances),
            "signals": len(self.signals),
            "lineup_entries": len(self.lineups),
            "odds": len(self.odds),
        }


def _f(value) -> float | None:
    return None if value is None else float(value)


def _club_names(session: Session) -> dict[str, int]:
    """Normalized team name -> club id: the odds API's names, then our own."""
    short = {normalize(s): cid for cid, s in session.execute(select(m.Club.id, m.Club.short_name))}
    names = {name: short.get(normalize(code)) for name, code in ODDS_TEAMS.items()}
    for cid, name in session.execute(select(m.Club.id, m.Club.name)):
        names.setdefault(normalize(name), cid)
    return {k: v for k, v in names.items() if v is not None}


def _side(selection: str, club_of: dict[str, int], home: int, away: int) -> str | None:
    key = normalize(selection)
    if key in ("draw", "x", "tie"):
        return "draw"
    if key in ("home", "1"):
        return "home"
    if key in ("away", "2"):
        return "away"
    club = club_of.get(key)
    return "home" if club == home else "away" if club == away else None


def build_inputs(
    session: Session, season: m.Season, as_of: datetime, target_rounds: tuple[int, ...]
) -> FoldInputs:
    """Everything observable at `as_of` for projecting `target_rounds` of `season`."""
    if as_of.tzinfo is None:
        raise ValueError("as_of must be timezone-aware")
    prior = session.scalars(
        select(m.Season).where(m.Season.year_start == season.year_start - 1)
    ).first()
    seasons = [season.id] + ([prior.id] if prior else [])

    L = m.MarketListing
    history: dict[int, list] = defaultdict(list)
    for r in session.execute(
        select(L.player_id, L.club_id, L.position, L.price, L.valid_from, L.valid_to)
        .where(L.season_id == season.id, L.valid_from <= as_of)
        .order_by(L.player_id, L.valid_from, L.id)
    ):
        history[r.player_id].append(r)
    open_listings = []
    for player_id in sorted(history):
        rows = history[player_id]
        current = [r for r in rows if r.valid_to is None or r.valid_to > as_of]
        if not current:
            continue  # off the market at the cutoff
        now = current[-1]
        since = now.valid_from
        for r in reversed(rows):
            if r.club_id != now.club_id:
                break
            since = min(since, r.valid_from)
        open_listings.append(Listing(player_id, now.club_id, now.position, now.price, since))
    listings = tuple(open_listings)

    F, R, X = m.Fixture, m.Round, m.FixtureXg
    played = and_(F.status == "played", F.kickoff_at < as_of)
    fixtures = tuple(
        FixtureRow(
            id=r.id,
            season_id=r.season_id,
            round_number=r.number,
            kickoff_at=r.kickoff_at,
            home_club_id=r.home_club_id,
            away_club_id=r.away_club_id,
            home_score=r.home_score if r.is_played else None,
            away_score=r.away_score if r.is_played else None,
            home_xg=_f(r.home_xg) if r.is_played else None,
            away_xg=_f(r.away_xg) if r.is_played else None,
        )
        for r in session.execute(
            select(
                F.id,
                F.season_id,
                R.number,
                F.kickoff_at,
                F.home_club_id,
                F.away_club_id,
                F.home_score,
                F.away_score,
                X.home_xg,
                X.away_xg,
                played.label("is_played"),
            )
            .outerjoin(R, R.id == F.round_id)
            .outerjoin(X, X.fixture_id == F.id)
            .where(F.season_id.in_(seasons), or_(F.season_id == season.id, played))
            .order_by(F.kickoff_at, F.id)
        )
    )

    A, B, AX = m.Appearance, m.PointsBreakdown, m.AppearanceXg
    breakdown: dict[int, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    rows = session.execute(
        select(A, F.season_id, F.kickoff_at, AX.xg, AX.xa)
        .join(F, F.id == A.fixture_id)
        .outerjoin(AX, and_(AX.fixture_id == A.fixture_id, AX.player_id == A.player_id))
        .where(F.season_id.in_(seasons), played)
        .order_by(F.kickoff_at, A.fixture_id, A.player_id)
    ).all()
    ids = [r[0].id for r in rows]
    for i in range(0, len(ids), 20000):
        for appearance_id, points_type, points in session.execute(
            select(B.appearance_id, B.points_type, B.points).where(
                B.appearance_id.in_(ids[i : i + 20000])
            )
        ):
            breakdown[appearance_id][_COMPONENT_OF.get(points_type, "base")] += points
    appearances = tuple(
        AppearanceRow(
            fixture_id=a.fixture_id,
            season_id=season_id,
            kickoff_at=kickoff,
            player_id=a.player_id,
            club_id=a.club_id,
            minutes=a.minutes,
            started=a.started,
            points=a.points_total or 0,
            components=tuple(sorted(breakdown[a.id].items())) if a.id in breakdown else (),
            xg=_f(xg),
            xa=_f(xa),
        )
        for a, season_id, kickoff, xg, xa in rows
    )

    S = m.AvailabilitySignal
    signals = tuple(
        Signal(
            r.player_id,
            r.source,
            r.status,
            _f(r.play_probability),
            r.expected_return,
            r.observed_at,
            r.detail != NO_LONGER_LISTED,
        )
        for r in session.execute(
            select(S)
            .where(S.season_id == season.id, S.player_id.is_not(None), S.observed_at <= as_of)
            .order_by(S.observed_at, S.id)
        ).scalars()
    )

    Lu, Lp = m.Lineup, m.LineupPlayer
    versions = session.execute(
        select(Lu.id, Lu.fixture_id, Lu.source, Lu.kind, Lu.observed_at)
        .join(F, F.id == Lu.fixture_id)
        .where(F.season_id == season.id, Lu.observed_at <= as_of)
        .order_by(Lu.fixture_id, Lu.source, Lu.observed_at, Lu.id)
    ).all()
    newest = {(v.fixture_id, v.source): v for v in versions}
    chosen = {v.id: v for v in newest.values()}
    lineups = tuple(
        LineupEntry(
            chosen[r.lineup_id].fixture_id,
            chosen[r.lineup_id].source,
            chosen[r.lineup_id].kind,
            chosen[r.lineup_id].observed_at,
            r.player_id,
            r.role,
        )
        for r in session.execute(
            select(Lp.lineup_id, Lp.player_id, Lp.role)
            .where(Lp.lineup_id.in_(list(chosen)), Lp.player_id.is_not(None))
            .order_by(Lp.lineup_id, Lp.player_id)
        )
    )

    O = m.OddsQuote  # noqa: E741
    club_of = _club_names(session)
    odds = tuple(
        OddsRow(
            o.fixture_id,
            o.bookmaker,
            o.market_type,
            o.selection,
            _side(o.selection, club_of, home, away),
            _f(o.line),
            float(o.decimal_odds),
            o.fetched_at,
        )
        for o, home, away in session.execute(
            select(O, F.home_club_id, F.away_club_id)
            .join(F, F.id == O.fixture_id)
            .where(F.season_id == season.id, O.fetched_at <= as_of)
            .order_by(O.fixture_id, O.fetched_at, O.id)
        )
    )

    C = m.ClubSeasonStat
    club_stats = tuple(
        (r.club_id, r.source, r.as_of)
        for r in session.execute(
            select(C.club_id, C.source, C.as_of)
            .where(C.season_id.in_(seasons), C.as_of <= as_of)
            .order_by(C.club_id, C.as_of)
        )
    )

    return FoldInputs(
        season_slug=season.slug,
        season_id=season.id,
        prior_season_id=prior.id if prior else None,
        as_of=as_of,
        target_rounds=tuple(sorted(set(target_rounds))),
        listings=listings,
        fixtures=fixtures,
        appearances=appearances,
        signals=signals,
        lineups=lineups,
        odds=odds,
        club_stats=club_stats,
    )
