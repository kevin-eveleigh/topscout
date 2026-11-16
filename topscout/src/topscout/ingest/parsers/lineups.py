"""Lineups and kickoffs from sportsgambler.com, and Scorito's own pre-match lineups.

- `sportsgambler.list`: every upcoming (and recent) Eredivisie match with its local
  kickoff time, weeks ahead. It checks Scorito's calendar from a source the server can
  reach: a match that moved raises a `kickoff_moved` notice, and a round whose
  deadline-setting first match moved (while Scorito's deadline didn't) raises a
  `deadline_suspect` warning. Scorito's placeholder kickoffs (23:00 UTC, rounds the
  league hasn't scheduled yet) are never compared.
- `sportsgambler.lineup`: one match's predicted XI, or its confirmed XI and bench.
- Scorito's `matchoverview` shows the lineups ~30-45 minutes before kickoff; before the
  match starts they are stored here, not as appearances.

A lineup is versioned: a new `lineup` row only when a source's lineup for a fixture
changes, so what was known before a deadline can be rebuilt later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core import models as m
from topscout.ingest.parsers.availability import Players, _current_season, normalize
from topscout.ingest.parsers.base import Context, ParseError, Parser, Report
from topscout.ingest.sources import web
from topscout.ingest.sources.base import canonical, sha256

AMS = ZoneInfo("Europe/Amsterdam")
TOLERANCE = timedelta(minutes=10)
WATCH_AHEAD = timedelta(days=21)  # rounds whose deadline is this close get checked
SIDES = ("home", "away")

# sportsgambler's club names -> Scorito short names.
CLUBS = {
    "ajax": "AJA", "az alkmaar": "AZ", "cambuur": "CAM", "den haag": "ADO",
    "excelsior": "EXC", "feyenoord": "FEY", "fortuna sittard": "FOR", "go ahead e": "GAE",
    "groningen": "GRO", "heracles": "HER", "nac breda": "NAC", "nec nijmegen": "NEC",
    "pec zwolle": "PEC", "psv": "PSV", "sc heerenveen": "HEE", "sp rotterdam": "SPA",
    "telstar": "TEL", "twente": "TWE", "utrecht": "UTR", "volendam": "VOL",
    "willem ii": "WIL",
}  # fmt: skip


def is_placeholder(kickoff: datetime) -> bool:
    """Scorito dates unscheduled matches 23:00 UTC; no Eredivisie match starts at 01:00."""
    at = kickoff.astimezone(UTC)
    return (at.hour, at.minute) == (23, 0)


def _fmt(at: datetime) -> str:
    return at.astimezone(AMS).strftime("%a %d %b %H:%M")


class Clubs:
    def __init__(self, session: Session):
        short = {
            normalize(s): cid for cid, s in session.execute(select(m.Club.id, m.Club.short_name))
        }
        self.ids = {name: short.get(normalize(code)) for name, code in CLUBS.items()}
        for cid, name in session.execute(select(m.Club.id, m.Club.name)):
            self.ids.setdefault(normalize(name), cid)

    def id(self, name: str) -> int | None:
        return self.ids.get(normalize(name))


def fixture_for(session: Session, season_id: int, clubs: Clubs, home: str, away: str):
    """In a double round-robin each (home, away) pair meets once a season."""
    h, a = clubs.id(home), clubs.id(away)
    if h is None or a is None:
        return None
    return session.scalar(
        select(m.Fixture).where(
            m.Fixture.season_id == season_id,
            m.Fixture.home_club_id == h,
            m.Fixture.away_club_id == a,
        )
    )


# --- writing a lineup version ---------------------------------------------------------------


@dataclass(frozen=True)
class Slot:
    side: str
    role: str
    name: str
    player_id: int | None = None
    shirt: int | None = None


def write_lineup(
    session: Session,
    fixture_id: int,
    source: str,
    kind: str,
    formations: tuple[str | None, str | None],
    slots: list[Slot],
    ctx: Context,
) -> str:
    content = sha256(
        canonical([kind, *formations, sorted((s.side, s.role, normalize(s.name)) for s in slots)])
    )
    at = ctx.observed_at
    # The version in force when this page was seen: the newest one for a live fetch, an
    # older one when a reparse replays history, so a replay stores nothing twice.
    latest = session.scalars(
        select(m.Lineup)
        .where(
            m.Lineup.fixture_id == fixture_id,
            m.Lineup.source == source,
            m.Lineup.observed_at <= at,
        )
        .order_by(m.Lineup.observed_at.desc(), m.Lineup.id.desc())
        .limit(1)
    ).first()
    # A confirmed XI may come without a bench: then a player not in it may still be on
    # the bench, not out of the squad (slice 7, R24).
    benches = {side: any(s.side == side and s.role == "bench" for s in slots) for side in SIDES}
    if latest is not None and latest.content_hash == content:
        latest.last_seen_at = max(latest.last_seen_at, at)
        if latest.bench_listed_home is None:  # a version from before the flag existed
            latest.bench_listed_home, latest.bench_listed_away = benches["home"], benches["away"]
        _fill_unmatched(session, latest, slots)
        return "same"
    lineup = m.Lineup(
        fixture_id=fixture_id,
        source=source,
        kind=kind,
        formation_home=formations[0],
        formation_away=formations[1],
        observed_at=at,
        last_seen_at=at,
        content_hash=content,
        provenance=source,
        parser_version=ctx.parser_version,
        raw_payload_id=ctx.raw.id,
        bench_listed_home=benches["home"],
        bench_listed_away=benches["away"],
    )
    session.add(lineup)
    session.flush()
    session.add_all(
        m.LineupPlayer(
            lineup_id=lineup.id, side=s.side, role=s.role, player_id=s.player_id, name=s.name,
            shirt=s.shirt,
        )
        for s in slots
    )  # fmt: skip
    return "new"


@dataclass(frozen=True)
class Rematched:
    club: str
    name: str  # as the source wrote it
    player_id: int
    player: str  # the market's name
    rows: int  # lineup rows it fills (one per version that named him)


def rematch(session: Session, *, write: bool, source: str = "sportsgambler") -> list[Rematched]:
    """Names in stored lineups that no player was matched to, matched again with today's
    rules against the market as it was at each version's time (2026-11-16, after the
    matcher learned spelled-out letters, cut names and typos). Only empty rows are
    filled; a placed name is never changed. With `write=False`, only what it would do."""
    P, L, F = m.LineupPlayer, m.Lineup, m.Fixture
    rows = session.execute(
        select(P, L.observed_at, F.season_id, F.home_club_id, F.away_club_id)
        .join(L, L.id == P.lineup_id)
        .join(F, F.id == L.fixture_id)
        .where(L.source == source, P.player_id.is_(None))
        .order_by(L.observed_at, P.id)
    ).all()
    clubs = dict(session.execute(select(m.Club.id, m.Club.short_name)).all())
    markets: dict[tuple[int, datetime], Players] = {}
    found: dict[tuple[int, str, int], list[m.LineupPlayer]] = {}
    for row, at, season_id, home, away in rows:
        players = markets.get((season_id, at))
        if players is None:
            players = markets[(season_id, at)] = Players(session, season_id, at)
        club = home if row.side == "home" else away
        pid = players.match(row.name, club)
        if pid is not None:
            found.setdefault((club, row.name, pid), []).append(row)
    names = dict(
        session.execute(
            select(m.Player.id, m.Player.name).where(m.Player.id.in_({k[2] for k in found}))
        ).all()
    )
    out = []
    for (club, name, pid), hits in sorted(
        found.items(), key=lambda x: (clubs.get(x[0][0], ""), x[0][1])
    ):
        if write:
            for row in hits:
                row.player_id = pid
        out.append(Rematched(clubs.get(club, "?"), name, pid, names.get(pid, "?"), len(hits)))
    return out


def _fill_unmatched(session: Session, lineup: m.Lineup, slots: list[Slot]) -> None:
    """The same version seen again (a later poll, or a reparse): a name the matcher missed
    then and places now gets its player. A name it placed is never changed."""
    found = {(s.side, s.role, normalize(s.name)): s.player_id for s in slots if s.player_id}
    if not found:
        return
    for row in session.scalars(
        select(m.LineupPlayer).where(
            m.LineupPlayer.lineup_id == lineup.id, m.LineupPlayer.player_id.is_(None)
        )
    ):
        row.player_id = found.get((row.side, row.role, normalize(row.name)))


# --- the list: kickoffs weeks ahead -----------------------------------------------------------


@dataclass(frozen=True)
class Card:
    day: int
    month: int
    time: str  # "20:00", Amsterdam time
    home: str
    away: str
    status: str | None  # "predicted", "confirmed" or None (no lineup yet)
    sportsgambler_id: int | None

    def kickoff(self, around: datetime) -> datetime:
        """The year is not on the page: take the one that puts the match nearest `around`."""
        hh, mm = (int(x) for x in self.time.split(":"))
        options = []
        for year in (around.year - 1, around.year, around.year + 1):
            try:
                local = datetime(year, self.month, self.day, hh, mm, tzinfo=AMS)
            except ValueError:
                continue
            options.append(local.astimezone(UTC))
        return min(options, key=lambda at: abs(at - around))


MONTHS = {
    m: i
    for i, m in enumerate(
        ["january", "february", "march", "april", "may", "june", "july", "august",
         "september", "october", "november", "december"],
        start=1,
    )
}  # fmt: skip


def cards(body: bytes) -> list[Card]:
    soup = BeautifulSoup(body, "html.parser")
    out, day = [], None
    for el in soup.select("h3.date-headline, .table-row-loneups"):
        if el.name == "h3":
            match = re.search(r"(\d{1,2})\s+([A-Za-z]+)", el.get_text(" ", strip=True))
            day = (int(match.group(1)), MONTHS.get(match.group(2).lower())) if match else None
            continue
        teams = [t.get_text(strip=True) for t in el.select(".fxs-team")]
        time_el = el.select_one(".fxs-time")
        if day is None or day[1] is None or len(teams) != 2 or time_el is None:
            continue
        time = time_el.get_text(strip=True)
        if not re.fullmatch(r"\d{1,2}:\d{2}", time):
            continue  # postponed matches show a word instead of a time
        button = el.select_one(".lineups-toggle-button")
        label = button.get_text(" ", strip=True).lower() if button else ""
        status = (
            "confirmed" if "confirmed" in label else "predicted" if "predicted" in label else None
        )
        sg_id = button.get("id", "") if button else ""
        out.append(
            Card(
                day=day[0], month=day[1], time=time, home=teams[0], away=teams[1], status=status,
                sportsgambler_id=int(sg_id) if sg_id.isdigit() else None,
            )
        )  # fmt: skip
    return out


class SportsgamblerList(Parser):
    adapter = web.SPORTSGAMBLER_LIST
    version = 1
    provenance = "manual"  # writes no rows of its own: alerts only

    def parse(self, body: bytes, params: dict[str, Any]) -> list[Card]:
        found = cards(body)
        if not found:
            raise ParseError("no match cards found: the page layout may have changed")
        return found

    def apply(self, session: Session, parsed: list[Card], ctx: Context) -> Report:
        report = Report()
        at = ctx.observed_at
        season = _current_season(session, at)
        clubs = Clubs(session)
        seen: dict[int, datetime] = {}
        moved = set()
        for card in parsed:
            fixture = fixture_for(session, season.id, clubs, card.home, card.away)
            if fixture is None:
                report.pending["fixture"] += 1
                continue
            kickoff = card.kickoff(at)
            seen[fixture.id] = kickoff
            report.counts["matched"] += 1
            if (
                kickoff > at
                and not is_placeholder(fixture.kickoff_at)
                and abs(fixture.kickoff_at - kickoff) > TOLERANCE
            ):
                key = f"fixture:{fixture.id}"
                moved.add(key)
                alerts.raise_alert(
                    session, "kickoff_moved", key,
                    f"{card.home} - {card.away}: sportsgambler says {_fmt(kickoff)}, "
                    f"Scorito still {_fmt(fixture.kickoff_at)} (Amsterdam time)",
                    severity="info",
                    details={"fixture_id": fixture.id, "sportsgambler": kickoff.isoformat(),
                             "scorito": fixture.kickoff_at.isoformat()},
                    now=at,
                )  # fmt: skip
        alerts.resolve(session, "kickoff_moved", keep=moved or {"<none>"}, now=at)
        report.counts["deadlines_checked"] = self._deadlines(session, season.id, seen, at)
        return report

    @staticmethod
    def _deadlines(
        session: Session, season_id: int, seen: dict[int, datetime], at: datetime
    ) -> int:
        """A deadline is the round's first kickoff. If sportsgambler moves the match that
        set it, or lists a kickoff before it, Scorito's deadline is suspect."""
        rounds = session.scalars(
            select(m.Round).where(
                m.Round.season_id == season_id,
                m.Round.deadline_at > at,
                m.Round.deadline_at <= at + WATCH_AHEAD,
            )
        ).all()
        suspect = set()
        for rnd in rounds:
            fixtures = session.scalars(select(m.Fixture).where(m.Fixture.round_id == rnd.id)).all()
            listed = [(f, seen[f.id]) for f in fixtures if f.id in seen]
            if not listed:
                continue
            first = min(k for _, k in listed)
            setters = [(f, k) for f, k in listed if f.kickoff_at == rnd.deadline_at]
            problem = None
            if first < rnd.deadline_at - TOLERANCE:
                problem = f"a match kicks off {_fmt(first)}, before the deadline"
            elif setters and all(abs(k - rnd.deadline_at) > TOLERANCE for _, k in setters):
                problem = f"its first match moved to {_fmt(setters[0][1])}"
            if problem:
                key = f"round:{rnd.number}"
                suspect.add(key)
                alerts.raise_alert(
                    session, "deadline_suspect", key,
                    f"Round {rnd.number}: {problem}; Scorito's deadline still says "
                    f"{_fmt(rnd.deadline_at)} (per sportsgambler)",
                    severity="warning",
                    details={"round": rnd.number, "deadline": rnd.deadline_at.isoformat(),
                             "first_kickoff": first.isoformat()},
                    now=at,
                )  # fmt: skip
        alerts.resolve(session, "deadline_suspect", keep=suspect or {"<none>"}, now=at)
        return len(rounds)


# --- one match's lineups ----------------------------------------------------------------------


@dataclass(frozen=True)
class Detail:
    kind: str
    formations: tuple[str | None, str | None]
    slots: list[Slot]


class SportsgamblerLineup(Parser):
    """Version 2: the bench's names written without their letters ("Soerensen"), cut after
    three words ("T. van den") or one letter off ("Hawkings") match (`match_name`), and a
    version seen again fills in a name it missed before (2026-11-16)."""

    adapter = web.SPORTSGAMBLER_LINEUP
    version = 2
    provenance = "sportsgambler"

    def parse(self, body: bytes, params: dict[str, Any]) -> Detail:
        soup = BeautifulSoup(body, "html.parser")
        text = soup.get_text(" ", strip=True)
        kind = (
            "confirmed"
            if "Confirmed Lineup" in text
            else "predicted"
            if "Predicted Lineup" in text
            else None
        )
        if kind is None:
            raise ParseError("neither a predicted nor a confirmed lineup")
        slots = []
        for side in ("home", "away"):
            names = [
                n.get_text(" ", strip=True) for n in soup.select(f".lineups-{side} .player-name")
            ]
            if len(names) != 11:
                raise ParseError(f"{side} XI has {len(names)} players")
            slots += [Slot(side, "starting", name) for name in names]
        for side, block in zip(("home", "away"), soup.select(".lineups-sub"), strict=False):
            for li in block.select(".sub-player"):
                no = li.select_one(".sub-player-no")
                shirt = (
                    int(no.get_text(strip=True))
                    if no and no.get_text(strip=True).isdigit()
                    else None
                )
                if no:
                    no.extract()
                name = li.get_text(" ", strip=True)
                if name:
                    slots.append(Slot(side, "bench", name, shirt=shirt))
        forms = [f.get_text(strip=True) or None for f in soup.select(".lineups-toggle-formation")]
        formations = (forms[0] if forms else None, forms[1] if len(forms) > 1 else None)
        return Detail(kind, formations, slots)  # fmt: skip

    def apply(self, session: Session, parsed: Detail, ctx: Context) -> Report:
        report = Report()
        at = ctx.observed_at
        season = _current_season(session, at)
        clubs = Clubs(session)
        fixture = fixture_for(session, season.id, clubs, ctx.params["home"], ctx.params["away"])
        if fixture is None:
            report.pending["fixture"] += 1
            return report
        players = Players(session, season.id, at)
        side_club = {"home": fixture.home_club_id, "away": fixture.away_club_id}
        slots = [
            Slot(s.side, s.role, s.name, players.match(s.name, side_club[s.side]), s.shirt)
            for s in parsed.slots
        ]
        report.counts[write_lineup(session, fixture.id, "sportsgambler", parsed.kind,
                                   parsed.formations, slots, ctx)] += 1  # fmt: skip
        report.counts["unmatched"] = sum(s.player_id is None for s in slots)
        return report
