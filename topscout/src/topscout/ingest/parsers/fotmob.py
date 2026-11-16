"""FotMob: per-match expected goals (Opta's model), for ideas 8 and 9 (docs/backtest.md).

- `fotmob.league`: a season's match list. It writes no rows; the worker reads it to
  know which finished matches to fetch.
- `fotmob.match`: one match's details. A finished match with team xG writes one
  `fixture_xg` row (each side's xG and non-penalty xG) and one `appearance_xg` row per
  player FotMob lists (xG, npxG, xA, minutes). FotMob leaves out a zero, so a missing
  number reads as 0.

A FotMob match is our fixture with the same clubs (by FotMob's team id) within four
days. A FotMob player is ours by name, first among the players Scorito has playing for
his club in that fixture, then among the club's market players that day; one that
matches none keeps `player_id` None, and a reparse tries again.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timedelta
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.ingest.parsers.availability import Players, match_name, normalize
from topscout.ingest.parsers.base import Context, ParseError, Parser, Report, need, upsert
from topscout.ingest.sources import web
from topscout.ingest.sources.scorito import utc

# FotMob's team ids -> Scorito short names (every Eredivisie club of 2024-25 to 2026-27).
TEAMS = {
    10217: "ADO", 8593: "AJA", 4116: "ALM", 10229: "AZ", 7788: "CAM", 10218: "EXC",
    6422: "FOR", 10235: "FEY", 6433: "GAE", 8674: "GRO", 10228: "HEE", 9791: "HER",
    9761: "NAC", 8464: "NEC", 6413: "PEC", 8640: "PSV", 10219: "RKC", 8614: "SPA",
    6414: "TEL", 8611: "TWE", 9908: "UTR", 6601: "VOL", 8525: "WIL",
}  # fmt: skip
FIXTURE_WINDOW = timedelta(days=4)


def _json(body: bytes) -> dict[str, Any]:
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ParseError(f"not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ParseError("expected an object")
    return data


def league_matches(body: bytes) -> list[dict[str, Any]]:
    """Every match of a FotMob season page: id, team ids, kickoff, finished."""
    out = []
    for x in need(_json(body), "fixtures", "allMatches"):
        status = x.get("status") or {}
        out.append(
            {
                "match_id": int(x["id"]),
                "home": int(x["home"]["id"]),
                "away": int(x["away"]["id"]),
                "kickoff": utc(status.get("utcTime")),
                "finished": bool(status.get("finished")) and not status.get("cancelled"),
            }
        )
    return out


def _dec(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    return Decimal(str(value))


def _team_stats(content: dict[str, Any]) -> dict[str, list]:
    """Key -> [home, away] for every stat of the whole match (the first one wins)."""
    out: dict[str, list] = {}
    for group in content.get("stats", {}).get("Periods", {}).get("All", {}).get("stats", []):
        for s in group.get("stats", []):
            if s.get("key") and s.get("stats") and s["key"] not in out:
                out[s["key"]] = s["stats"]
    return out


def _player_stats(entry: dict[str, Any]) -> dict[str, Any]:
    vals = {}
    for block in entry.get("stats", []):
        for s in (block.get("stats") or {}).values():
            if s.get("key"):
                vals.setdefault(s["key"], (s.get("stat") or {}).get("value"))
    return vals


class FotmobLeague(Parser):
    adapter = web.FOTMOB_LEAGUE
    version = 1
    provenance = "fotmob"

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        return league_matches(body)

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        report = Report()
        report.counts["matches"] = len(parsed)
        report.counts["finished"] = sum(x["finished"] for x in parsed)
        return report


class FotmobMatch(Parser):
    """Version 2: the looser name matching of `match_name` (2026-11-16)."""

    adapter = web.FOTMOB_MATCH
    version = 2
    provenance = "fotmob"

    def parse(self, body: bytes, params: dict[str, Any]) -> dict[str, Any]:
        data = _json(body)
        general = need(data, "general")
        status = need(data, "header", "status")
        content = need(data, "content")
        teams = _team_stats(content)
        xg, npxg = teams.get("expected_goals"), teams.get("expected_goals_non_penalty")
        names = {}
        for side in ("homeTeam", "awayTeam"):
            team = (content.get("lineup") or {}).get(side) or {}
            for p in (team.get("starters") or []) + (team.get("subs") or []):
                full = f"{p.get('firstName') or ''} {p.get('lastName') or ''}".strip()
                if p.get("id") and full:
                    names[int(p["id"])] = full
        players = []
        for entry in (content.get("playerStats") or {}).values():
            vals = _player_stats(entry)
            players.append(
                {
                    "fotmob_player_id": int(entry["id"]),
                    "name": entry.get("name") or "",
                    "full_name": names.get(int(entry["id"])),
                    "team": int(entry["teamId"]),
                    "minutes": int(vals.get("minutes_played") or 0),
                    "xg": _dec(vals.get("expected_goals")) or Decimal(0),
                    "npxg": _dec(vals.get("expected_goals_non_penalty")) or Decimal(0),
                    "xa": _dec(vals.get("expected_assists")) or Decimal(0),
                }
            )
        return {
            "match_id": int(need(general, "matchId")),
            "home": int(need(general, "homeTeam", "id")),
            "away": int(need(general, "awayTeam", "id")),
            "kickoff": utc(general.get("matchTimeUTCDate")),
            "finished": bool(status.get("finished")) and not status.get("cancelled"),
            "xg": [_dec(v) for v in xg] if xg and None not in xg else None,
            "npxg": [_dec(v) for v in npxg] if npxg and None not in npxg else None,
            "players": sorted(players, key=lambda p: p["fotmob_player_id"]),
        }

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        report = Report()
        if not parsed["finished"]:
            report.counts["unfinished"] = 1
            return report
        if parsed["xg"] is None:
            report.counts["no_xg"] = 1
            return report
        fixture = find_fixture(session, parsed["home"], parsed["away"], parsed["kickoff"])
        if fixture is None:  # a play-off, or a club missing from TEAMS
            report.pending["fixture"] += 1
            return report
        stamp = ctx.stamp()
        npxg = parsed["npxg"] or [None, None]
        upsert(
            session,
            m.FixtureXg,
            [{
                "fixture_id": fixture.id,
                "fotmob_match_id": parsed["match_id"],
                "home_xg": parsed["xg"][0], "away_xg": parsed["xg"][1],
                "home_npxg": npxg[0], "away_npxg": npxg[1],
                **stamp,
            }],
            ["fixture_id"],
        )  # fmt: skip
        club_of = {parsed["home"]: fixture.home_club_id, parsed["away"]: fixture.away_club_id}
        matcher = Matcher(session, fixture)
        rows = []
        for p in parsed["players"]:
            club = club_of.get(p["team"])
            if club is None:
                report.pending["team"] += 1
                continue
            rows.append({
                "fixture_id": fixture.id, "club_id": club,
                "fotmob_player_id": p["fotmob_player_id"], "name": p["name"][:128],
                "player_id": matcher.match(p, club),
                "minutes": p["minutes"], "xg": p["xg"], "npxg": p["npxg"], "xa": p["xa"],
                **stamp,
            })  # fmt: skip
        # One FotMob player per player: a name two of them matched names neither.
        twice = {pid for pid, n in Counter(r["player_id"] for r in rows).items() if n > 1}
        for r in rows:
            if r["player_id"] in twice:
                r["player_id"] = None
        matcher.pair_leftovers(rows)
        session.execute(delete(m.AppearanceXg).where(m.AppearanceXg.fixture_id == fixture.id))
        if rows:
            session.execute(m.AppearanceXg.__table__.insert(), rows)
        played = [r for r in rows if r["minutes"] > 0]
        report.counts["fixtures"] = 1
        report.counts["players"] = len(played)
        report.counts["matched"] = sum(r["player_id"] is not None for r in played)
        if len(played) > report.counts["matched"]:
            report.pending["player"] += len(played) - report.counts["matched"]
        return report


def find_fixture(session: Session, home: int, away: int, at: datetime | None):
    clubs = {
        normalize(short): cid
        for cid, short in session.execute(select(m.Club.id, m.Club.short_name))
    }
    h, a = clubs.get(normalize(TEAMS.get(home, ""))), clubs.get(normalize(TEAMS.get(away, "")))
    if h is None or a is None or at is None:
        return None
    F = m.Fixture
    return session.scalars(
        select(F)
        .where(
            F.home_club_id == h,
            F.away_club_id == a,
            F.kickoff_at.between(at - FIXTURE_WINDOW, at + FIXTURE_WINDOW),
        )
        .order_by(func.abs(func.extract("epoch", F.kickoff_at - at)), F.id)
        .limit(1)
    ).first()


class Matcher:
    """FotMob's names -> our players, for one fixture: those Scorito has playing for the
    club in it first, then the club's market players at kickoff."""

    def __init__(self, session: Session, fixture: m.Fixture):
        A, P = m.Appearance, m.Player
        appearances = session.execute(
            select(A.player_id, A.club_id, A.minutes, P.name, P.display_name)
            .join(P, P.id == A.player_id)
            .where(A.fixture_id == fixture.id, A.minutes > 0)
            .order_by(A.player_id)
        ).all()
        self.played = [
            (r.player_id, normalize(name).split(), r.club_id)
            for r in appearances
            for name in dict.fromkeys(n for n in (r.name, r.display_name) if n)
        ]
        self.minutes = {r.player_id: (r.club_id, r.minutes, r.name) for r in appearances}
        self.market = Players(session, fixture.season_id, fixture.kickoff_at).rows

    def match(self, p: dict[str, Any], club: int) -> int | None:
        """Never across clubs: FotMob says which club he played for."""
        names = [n for n in (p["name"], p["full_name"]) if n]
        for pool in (self.played, self.market):
            own = [r for r in pool if r[2] == club]
            for name in names:
                if own and (pid := match_name(own, name, club)) is not None:
                    return pid
        return None

    def pair_leftovers(self, rows: list[dict[str, Any]]) -> None:
        """A spelling FotMob and Scorito don't share (Verheijdt / Verheydt, Hawkings /
        Hawkins, Weslley Pinto / Weslley Patati): within one club in this fixture, a
        FotMob player no name rule matched takes the one Scorito player left over whose
        name is close (similarity >= 0.8), or who has his first name and played about
        as long (within 5 minutes). Only when exactly one candidate qualifies."""
        taken = {r["player_id"] for r in rows if r["player_id"] is not None}
        for r in rows:
            if r["player_id"] is not None or r["minutes"] <= 0:
                continue
            mine = normalize(r["name"])
            hits = []
            for pid, (club, minutes, name) in sorted(self.minutes.items()):
                if club != r["club_id"] or pid in taken:
                    continue
                theirs = normalize(name)
                close = SequenceMatcher(None, mine, theirs).ratio() >= 0.8
                same_first = mine.split()[:1] == theirs.split()[:1]
                if close or (same_first and abs(minutes - r["minutes"]) <= 5):
                    hits.append(pid)
            if len(hits) == 1:
                r["player_id"] = hits[0]
                taken.add(hits[0])
