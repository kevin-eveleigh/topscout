"""One resolver from what a source calls a club, a player or a match to ours.

Every source names things its own way: sportsgambler writes "sp rotterdam", the odds API
"sparta rotterdam", FotMob a team id, a Dutch outlet "Sparta". Each parser asks here
instead of keeping its own club dictionary, so a new spelling or a promoted club is added
once:

- **Clubs:** a source's own list (below) first, then our names, short names and aliases,
  each also without a leading FC/SC.
- **Players:** `match_name` against the market at a moment, in the player's club first
  (`Players`).
- **Fixtures:** by their two clubs; in a season each (home, away) pair meets once, and
  with a time the one nearest it within four days (`fixture`).

`check` raises an owner alert when a club playing now is missing from a source's list:
its data would otherwise be dropped without a word (each parser counts it as pending).
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta
from functools import cache

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from topscout.core import alerts
from topscout.core import models as m

# --- the sources' own club names -> Scorito short names ---------------------------------------

SPORTSGAMBLER = {
    "ajax": "AJA", "az alkmaar": "AZ", "cambuur": "CAM", "den haag": "ADO",
    "excelsior": "EXC", "feyenoord": "FEY", "fortuna sittard": "FOR", "go ahead e": "GAE",
    "groningen": "GRO", "heracles": "HER", "nac breda": "NAC", "nec nijmegen": "NEC",
    "pec zwolle": "PEC", "psv": "PSV", "sc heerenveen": "HEE", "sp rotterdam": "SPA",
    "telstar": "TEL", "twente": "TWE", "utrecht": "UTR", "volendam": "VOL",
    "willem ii": "WIL",
}  # fmt: skip
# The odds API's team names (as in the legacy odds history).
ODDS = {
    "ado den haag": "ADO", "ajax": "AJA", "az alkmaar": "AZ", "excelsior": "EXC",
    "fc twente enschede": "TWE", "fc utrecht": "UTR", "fc volendam": "VOL", "fc zwolle": "PEC",
    "feyenoord": "FEY", "fortuna sittard": "FOR", "go ahead eagles": "GAE", "groningen": "GRO",
    "heerenveen": "HEE", "heracles almelo": "HER", "nac breda": "NAC", "nec nijmegen": "NEC",
    "psv eindhoven": "PSV", "sc cambuur": "CAM", "sc telstar": "TEL",
    "sparta rotterdam": "SPA", "willem ii": "WIL",
}  # fmt: skip
# FotMob's team ids (every Eredivisie club of 2024-25 to 2026-27).
FOTMOB = {
    10217: "ADO", 8593: "AJA", 4116: "ALM", 10229: "AZ", 7788: "CAM", 10218: "EXC",
    6422: "FOR", 10235: "FEY", 6433: "GAE", 8674: "GRO", 10228: "HEE", 9791: "HER",
    9761: "NAC", 8464: "NEC", 6413: "PEC", 8640: "PSV", 10219: "RKC", 8614: "SPA",
    6414: "TEL", 8611: "TWE", 9908: "UTR", 6601: "VOL", 8525: "WIL",
}  # fmt: skip
# fcupdate.nl's club slugs.
FCUPDATE = {
    "ado": "ADO", "ajax": "AJA", "az": "AZ", "cambuur": "CAM", "excelsior": "EXC",
    "feyenoord": "FEY", "fortuna": "FOR", "go-ahead": "GAE", "groningen": "GRO",
    "heerenveen": "HEE", "heracles": "HER", "nac": "NAC", "nec": "NEC", "pec": "PEC",
    "psv": "PSV", "sparta-rotterdam": "SPA", "telstar": "TEL", "twente": "TWE",
    "fc-utrecht": "UTR", "volendam": "VOL", "willem-ii": "WIL",
}  # fmt: skip
# blessuresenschorsingen.nl's club headings (since its redesign of 2026-12-09), normalized;
# a heading not listed is resolved as a club name.
BLESSURES = {
    "ado den haag": "ADO", "ajax": "AJA", "az": "AZ", "excelsior": "EXC",
    "fc groningen": "GRO", "fc twente": "TWE", "fc utrecht": "UTR", "feyenoord": "FEY",
    "fortuna sittard": "FOR", "go ahead eagles": "GAE", "n e c nijmegen": "NEC",
    "pec zwolle": "PEC", "psv": "PSV", "sc cambuur": "CAM", "sc heerenveen": "HEE",
    "sparta rotterdam": "SPA", "telstar": "TEL", "willem ii": "WIL",
}  # fmt: skip
NAMES = {"sportsgambler": SPORTSGAMBLER, "odds": ODDS}
LISTS = {
    "sportsgambler": set(SPORTSGAMBLER.values()),
    "odds": set(ODDS.values()),
    "fotmob": set(FOTMOB.values()),
    "fcupdate": set(FCUPDATE.values()),
}


# --- players --------------------------------------------------------------------------------


def normalize(name: str) -> str:
    folded = unicodedata.normalize("NFKD", name)
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    for raw, plain in (("ø", "o"), ("Ø", "o"), ("ß", "ss"), ("ð", "d"), ("Ð", "d"),
                       ("þ", "th"), ("Þ", "th"), ("æ", "ae"), ("Æ", "ae"), ("ł", "l"),
                       ("Ł", "l")):  # fmt: skip
        folded = folded.replace(raw, plain)
    return re.sub(r"[^a-z0-9]+", " ", folded.lower()).strip()


class Players:
    """Market players (open listings at `at`) with their current club."""

    def __init__(self, session: Session, season_id: int, at: datetime):
        rows = session.execute(
            select(m.Player.id, m.Player.name, m.MarketListing.club_id)
            .join(m.MarketListing, m.MarketListing.player_id == m.Player.id)
            .where(
                m.MarketListing.season_id == season_id,
                m.MarketListing.valid_from <= at,
                (m.MarketListing.valid_to.is_(None)) | (m.MarketListing.valid_to > at),
            )
        ).all()
        self.rows = [(pid, normalize(name).split(), club) for pid, name, club in rows]
        self.clubs = Clubs(session)

    def club(self, code: str | None) -> int | None:
        return self.clubs.id(code)

    def match(self, name: str, club_id: int | None) -> int | None:
        return match_name(self.rows, name, club_id)


@cache
def fold(token: str) -> str:
    """A spelling key for a name a source wrote without its letters: sportsgambler's
    "Soerensen", "Hansen-Aaroeen", "Oerjasaeter" and "Buerger" for the market's Sørensen,
    Aaröen, Ørjasæter and Bürger (2026-11). Doubled letters go first ("aa", "ee"), then
    the spelled-out umlauts."""
    squeezed = re.sub(r"(.)\1+", r"\1", token)
    return squeezed.replace("oe", "o").replace("ae", "a").replace("ue", "u")


def _one_edit(a: str, b: str) -> bool:
    """One letter added, dropped or changed: "Hawkings" for "Hawkins"."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i + 1 :] == b[i + 1 :] if len(a) == len(b) else a[i:] == b[i + 1 :]


def match_name(rows: list[tuple[int, list[str], int]], name: str, club_id: int | None):
    """The one player in `rows` (id, normalized name tokens, club) that `name` names: in
    his club first, then anywhere; each first as written, then spelled loosely (`fold`).
    None when no rule singles one out, and a rule that fits two players ends the search
    in that pool: a looser rule never gets to guess."""
    tokens = normalize(name).split()
    if not tokens:
        return None
    candidates = [r for r in rows if club_id is None or r[2] == club_id]
    pools = ((candidates, True), (rows, False)) if club_id is not None else ((rows, False),)
    for pool, in_club in pools:
        found = _match_in(pool, tokens, in_club)
        if found:
            return found
    return None


def _match_in(pool: list[tuple[int, list[str], int]], tokens: list[str], in_club: bool):
    """The player id; 0 when a rule fits two (this pool stops: no looser spelling or rule
    gets to guess, as before); None when nothing fits."""
    for spell in (str, fold):
        found = _rule_match(
            [(pid, [spell(x) for x in t]) for pid, t, _ in pool],
            [spell(x) for x in tokens],
            in_club and spell is fold,
        )
        if found is not None:
            return found
    return None


def _rule_match(pool: list[tuple[int, list[str]]], tokens: list[str], typos: bool):
    rules = [
        lambda t: t == tokens,
        # "Ivan Márquez" for "Iván Márquez Álvarez": a two-part surname cut short
        lambda t: len(tokens) >= 2 and t[: len(tokens)] == tokens,
        # "M. Sin" / "Sin": an initial or no first name, the same surname
        lambda t: (
            len(tokens) >= 2
            and len(tokens[0]) == 1
            and t[-len(tokens) + 1 :] == tokens[1:]
            and t[0].startswith(tokens[0])
        ),
        # "T. van den" for "Tobias van den Elshout", "L. Vennegoor of" for "Lucas Vennegoor
        # of Hesselink": sportsgambler's bench cuts a long name after three words (2026-11)
        lambda t: (
            len(tokens) >= 3
            and len(tokens[0]) == 1
            and len(t) > len(tokens)
            and t[0].startswith(tokens[0])
            and t[1 : len(tokens)] == tokens[1:]
        ),
        # "Dele Thomas" for "Ayodele Thomas" (N.E.C., 2026-10): a short form that ends the
        # first name, the same surname
        lambda t: (
            len(tokens) == 2 == len(t)
            and len(tokens[0]) >= 3
            and t[1] == tokens[1]
            and t[0].endswith(tokens[0])
        ),
        lambda t: t[-1] == tokens[-1] and (len(tokens) == 1 or t[0][0] == tokens[0][0]),
    ]
    if typos:  # in his own club only: "Jalen Hawkings", "Viktor Tsigankov" (2026-11)
        rules.append(
            lambda t: (
                len(t) == len(tokens) >= 2
                and t[:-1] == tokens[:-1]
                and len(tokens[-1]) >= 5
                and _one_edit(t[-1], tokens[-1])
            )
        )
    for rule in rules:
        hits = {pid for pid, t in pool if rule(t)}
        if len(hits) == 1:
            return hits.pop()
        if len(hits) > 1:
            return 0  # ambiguous at this rule: don't guess with a looser one
    return None


# --- clubs ----------------------------------------------------------------------------------


class Clubs:
    """A source's club names -> our club ids: its own list (`NAMES`) first, then our
    names, short names and aliases, each also without a leading FC/SC."""

    PREFIX = re.compile(r"^(fc|sc|sbv|afc|bv|s c|f c) ")

    def __init__(self, session: Session, source: str | None = None):
        rows = session.execute(
            select(m.Club.id, m.Club.name, m.Club.short_name, m.Club.aliases)
        ).all()
        self.codes = {normalize(code): cid for cid, _, code, _ in rows}
        self.ids: dict[str, int] = {}
        for name, code in NAMES.get(source or "", {}).items():
            if (cid := self.codes.get(normalize(code))) is not None:
                self._add(name, cid)
        for cid, name, code, aliases in rows:
            for n in (name, code, *(aliases or [])):
                self._add(str(n), cid)

    def _add(self, name: str, cid: int) -> None:
        key = normalize(name)
        if key:
            self.ids.setdefault(key, cid)
            self.ids.setdefault(self.PREFIX.sub("", key), cid)

    def id(self, name: str | None) -> int | None:
        if not name:
            return None
        key = normalize(name)
        return self.ids.get(key) or self.ids.get(self.PREFIX.sub("", key))

    def code(self, short: str | None) -> int | None:
        """By Scorito's short name only ("AJA")."""
        return self.codes.get(normalize(short)) if short else None


# --- fixtures -------------------------------------------------------------------------------

# Scorito keeps placeholder kickoffs for rounds the league hasn't scheduled yet, so a
# fixture is found by its clubs within a window, not by an exact time.
FIXTURE_WINDOW = timedelta(days=4)


def fixture(
    session: Session, home: int | None, away: int | None, *, at: datetime | None = None,
    season_id: int | None = None,
) -> m.Fixture | None:  # fmt: skip
    """Our fixture between two clubs: in a season each (home, away) pair meets once; with
    `at`, the one nearest it within FIXTURE_WINDOW."""
    if home is None or away is None:
        return None
    F = m.Fixture
    q = select(F).where(F.home_club_id == home, F.away_club_id == away)
    if season_id is not None:
        q = q.where(F.season_id == season_id)
    if at is not None:
        q = q.where(F.kickoff_at.between(at - FIXTURE_WINDOW, at + FIXTURE_WINDOW)).order_by(
            func.abs(func.extract("epoch", F.kickoff_at - at)), F.id
        )
    else:
        q = q.order_by(F.id)
    return session.scalars(q.limit(1)).first()


# --- the guard ------------------------------------------------------------------------------

PLAYING = timedelta(days=14)


def unnamed(session: Session, now: datetime) -> dict[str, list[str]]:
    """source -> the clubs playing now (a fixture from two weeks ago on, the season's
    placeholders included) that the source's list has no name for."""
    F = m.Fixture
    playing = set(
        session.scalars(
            select(m.Club.short_name)
            .join(F, (F.home_club_id == m.Club.id) | (F.away_club_id == m.Club.id))
            .where(F.kickoff_at >= now - PLAYING)
            .distinct()
        )
    )
    return {s: sorted(playing - have) for s, have in LISTS.items() if playing - have}


def check(session: Session, now: datetime) -> dict[str, list[str]]:
    """Open or resolve `club_names` alerts, one per source. Run with the freshness check."""
    missing = unnamed(session, now)
    for source, codes in missing.items():
        alerts.raise_alert(
            session,
            "club_names",
            source,
            f"{source} has no name for {', '.join(codes)}: its lineups, odds or xG for "
            "them are dropped; add them to ingest/resolve.py",
            details={"clubs": codes},
            now=now,
        )
    alerts.resolve(session, "club_names", keep=set(missing) or {"<none>"}, now=now)
    return missing
