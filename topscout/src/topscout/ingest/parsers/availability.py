"""Availability as structured signals (no LLM: that is slice 7, design premise 6).

Three sources, one change stream (`availability_signal`):
- Scorito's own per-round flag (agent-fetched);
- blessuresenschorsingen.nl: OUT or a play probability, a reason, an expected return;
- fcupdate.nl: the Eredivisie injury and suspension list (JSON-LD), all unavailable.

Each payload is a complete list, so a player a source stops listing gets an `available`
row. Names from the two websites are matched to market players (open listings, by club
first). Unmatched names are kept with an empty player and surface in the admin view.
"""

from __future__ import annotations

import json
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from typing import Any, ClassVar

from bs4 import BeautifulSoup
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.core.availability import NO_LONGER_LISTED
from topscout.ingest.parsers.base import Context, ParseError, Parser, Report, season_for
from topscout.ingest.parsers.scorito_game import _content
from topscout.ingest.sources import scorito, web
from topscout.ingest.sources.base import canonical, sha256

log = logging.getLogger(__name__)

# --- one statement, and applying a complete list of them ----------------------------------


@dataclass(frozen=True)
class Statement:
    status: str  # available | doubtful | out
    reason: str | None = None
    play_probability: Decimal | None = None
    expected_return: date | None = None
    detail: str | None = None
    player_id: int | None = None
    club_id: int | None = None
    source_key: str | None = None  # the source's own id for an unmatched player
    source_player_name: str | None = None

    @property
    def subject(self) -> str:
        if self.player_id is not None:
            return f"player:{self.player_id}"
        return f"unmatched:{self.source_key or normalize(self.source_player_name or '')}"[:160]

    @property
    def content_hash(self) -> str:
        return sha256(
            canonical(
                [
                    self.status,
                    self.reason,
                    None if self.play_probability is None else str(self.play_probability),
                    None if self.expected_return is None else self.expected_return.isoformat(),
                    self.detail,
                ]
            )
        )


def apply_statements(
    session: Session,
    source: str,
    season_id: int,
    statements: list[Statement],
    ctx: Context,
    *,
    round_id: int | None = None,
) -> Report:
    report = Report()
    at = ctx.observed_at
    latest = {
        row.subject: row
        for row in session.scalars(
            select(m.AvailabilitySignal)
            .where(m.AvailabilitySignal.source == source, m.AvailabilitySignal.observed_at <= at)
            .distinct(m.AvailabilitySignal.subject)
            .order_by(
                m.AvailabilitySignal.subject,
                m.AvailabilitySignal.observed_at.desc(),
                m.AvailabilitySignal.id.desc(),
            )
        )
    }
    base = {"season_id": season_id, "source": source, "round_id": round_id, **ctx.stamp()}
    seen, unchanged = set(), []
    for st in statements:
        if st.subject in seen:
            continue  # a source listing a player twice: the first entry wins
        seen.add(st.subject)
        prev = latest.get(st.subject)
        if prev is not None and prev.content_hash == st.content_hash:
            unchanged.append(prev.id)
            continue
        session.add(
            m.AvailabilitySignal(
                **base,
                subject=st.subject,
                player_id=st.player_id,
                club_id=st.club_id,
                status=st.status,
                reason=st.reason,
                play_probability=st.play_probability,
                expected_return=st.expected_return,
                detail=st.detail,
                source_player_name=st.source_player_name,
                observed_at=at,
                last_seen_at=at,
                content_hash=st.content_hash,
            )
        )
        report.counts["changed"] += 1
    if unchanged:
        session.execute(
            update(m.AvailabilitySignal)
            .where(m.AvailabilitySignal.id.in_(unchanged), m.AvailabilitySignal.last_seen_at < at)
            .values(last_seen_at=at)
        )
    cleared = Statement(status="available", detail=NO_LONGER_LISTED)
    for subject, prev in latest.items():
        if subject in seen or prev.status == "available":
            continue
        session.add(
            m.AvailabilitySignal(
                **base,
                subject=subject,
                player_id=prev.player_id,
                club_id=prev.club_id,
                status=cleared.status,
                detail=cleared.detail,
                source_player_name=prev.source_player_name,
                observed_at=at,
                last_seen_at=at,
                content_hash=cleared.content_hash,
            )
        )
        report.counts["cleared"] += 1
    report.counts["listed"] = len(seen)
    report.counts["unchanged"] = len(unchanged)
    unmatched = sum(1 for st in statements if st.player_id is None)
    if unmatched:
        report.counts["unmatched"] = unmatched
    return report


class AvailabilityParser(Parser):
    source: str

    def reset(self, session: Session, since: datetime | None) -> None:
        stmt = delete(m.AvailabilitySignal).where(m.AvailabilitySignal.source == self.source)
        if since is not None:
            stmt = stmt.where(m.AvailabilitySignal.observed_at >= since)
        session.execute(stmt)


# --- matching names from the websites to market players -----------------------------------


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
        self.clubs = {
            normalize(short): cid
            for cid, short in session.execute(select(m.Club.id, m.Club.short_name))
        }

    def club(self, code: str | None) -> int | None:
        return self.clubs.get(normalize(code)) if code else None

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


def reason_of(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ("schors", "rode kaart", "gele kaart", "geel", "rood")):
        return "suspension"
    if "ziek" in t:
        return "illness"
    if any(
        k in t for k in ("blessure", "fractuur", "kruisband", "operatie", "klachten", "niet fit")
    ):
        return "injury"
    return "other" if t.strip() else "unknown"


def day(value: str, *, fmt: str) -> date | None:
    try:
        return datetime.strptime(value, fmt).date()
    except ValueError:
        return None


# --- the three sources ----------------------------------------------------------------------

SCORITO_STATUS: dict[int, tuple[str, str | None, str | None]] = {
    0: ("available", None, None),
    1: ("out", "unknown", "unavailable"),
    2: ("out", "injury", "injured"),
    3: ("doubtful", None, "questionable"),
    4: ("out", "injury", "long-term"),
}


class ScoritoAvailability(AvailabilityParser):
    adapter = scorito.AVAILABILITY
    version = 1
    source = "scorito"

    def parse(self, body: bytes, params: dict[str, Any]) -> dict[int, int]:
        data = _content(body)
        if not isinstance(data, list):
            raise ParseError("expected a list of player availability")
        out = {}
        for row in data:
            status = int(row.get("availabilityStatus", -1))
            if status not in SCORITO_STATUS:
                raise ParseError(f"unknown Scorito availability status {status}")
            out[int(row["playerId"])] = status
        return out

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        season = season_for(session, ctx.params)
        round_id = session.scalar(
            select(m.Round.id).where(
                m.Round.scorito_market_round_id == ctx.params.get("market_round_id")
            )
        )
        players = dict(
            session.execute(
                select(m.Player.scorito_player_id, m.Player.id).where(
                    m.Player.scorito_player_id.in_(list(parsed))
                )
            ).all()
        )
        statements = []
        report_pending = 0
        for scorito_id, code in sorted(parsed.items()):
            status, reason, detail = SCORITO_STATUS[code]
            if scorito_id not in players:
                report_pending += 1
                continue
            statements.append(
                Statement(status, reason, detail=detail, player_id=players[scorito_id])
            )
        report = apply_statements(
            session, self.source, season.id, statements, ctx, round_id=round_id
        )
        if report_pending:
            report.pending["player"] += report_pending
        return report


def _current_season(session: Session, at: datetime) -> m.Season:
    """The season whose rounds span `at` (else the latest): the websites carry no ids."""
    season = session.scalar(
        select(m.Season)
        .join(m.Round, m.Round.season_id == m.Season.id)
        .where(m.Round.starts_at <= at)
        .order_by(m.Round.starts_at.desc())
        .limit(1)
    )
    if season is None:
        raise ParseError("no season with started rounds to attach availability to")
    return season


@dataclass(frozen=True)
class Entry:
    name: str
    club_code: str | None
    status: str
    reason: str
    play_probability: Decimal | None
    expected_return: date | None
    detail: str | None
    source_key: str | None


class WebAvailability(AvailabilityParser):
    provenance = "manual"  # overridden per source below

    def entries(self, body: bytes) -> list[Entry]:
        raise NotImplementedError

    def parse(self, body: bytes, params: dict[str, Any]) -> list[Entry]:
        entries = self.entries(body)
        if not entries:
            raise ParseError("no entries found: the page layout may have changed")
        return entries

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        season = _current_season(session, ctx.observed_at)
        players = Players(session, season.id, ctx.observed_at)
        statements = []
        for e in parsed:
            club = players.club(e.club_code)
            statements.append(
                Statement(
                    status=e.status,
                    reason=e.reason,
                    play_probability=e.play_probability,
                    expected_return=e.expected_return,
                    detail=e.detail,
                    player_id=players.match(e.name, club),
                    club_id=club,
                    source_key=e.source_key,
                    source_player_name=e.name,
                )
            )
        return apply_statements(session, self.source, season.id, statements, ctx)


class Blessures(WebAvailability):
    """blessuresenschorsingen.nl: one card per player, with the club code, "Status OUT"
    or a play probability ("25%"), the reason and an expected return. Version 2: a name
    that starts a longer market name matches (`Players.match`). Version 3: a short first
    name that ends the market's ("Dele" for "Ayodele"). Version 4: the status comes from the
    card's status pill (OUT or a recovery percentage), not from the text after "Status":
    with an empty pill that was the player's role label (Basisspeler, Rotatiespeler,
    Reservespeler, Sterspeler: how much he plays, nothing to do with fitness), and
    "ROTATIESPELER" failed the whole page (Bárány, 2026-10-16). An empty pill with the
    Twijfelgeval icon is doubtful without a percentage; any other card we can't read is
    skipped with a warning. Version 5: names spelled without their letters, cut after
    three words, or one letter off in the player's own club match (`match_name`)."""

    adapter = web.BLESSURES
    version = 5
    source = provenance = "blessuresenschorsingen"
    # Their club codes, where they differ from Scorito's.
    CLUB_ALIASES: ClassVar[dict[str, str]] = {"AZA": "AZ"}

    def entries(self, body: bytes) -> list[Entry]:
        soup = BeautifulSoup(body, "html.parser")
        out = []
        for a in soup.find_all("a", href=re.compile(r"^/[a-z0-9-]+-\d+$")):
            if a.find("strong") is None:
                continue
            texts = [re.sub(r"\s+", " ", t).strip() for t in a.stripped_strings]
            if "Status" not in texts:
                continue
            name = a.find("strong").get_text(strip=True)
            code = next((t.split("·")[0].strip() for t in texts if "·" in t), None)
            pill = a.find("span", class_=re.compile(r"\brounded-full\b"))
            status_text = (pill.get_text(strip=True) if pill else "").upper()
            ret = next(
                (texts[i + 1] for i, t in enumerate(texts) if t.startswith("Verw. terugkeer")),
                "",
            )
            detail = next((t.removeprefix("- ").strip() for t in texts if t.startswith("- ")), "")
            icons = {img.get("alt") for img in a.find_all("img")}
            prob: Decimal | None
            if status_text == "OUT":
                status, prob = "out", Decimal(0)
            elif re.fullmatch(r"\d{1,3}%", status_text):
                prob = Decimal(status_text[:-1]) / 100
                status = "out" if prob == 0 else ("available" if prob == 1 else "doubtful")
            elif not status_text and "Twijfelgeval" in icons:
                status, prob = "doubtful", None
            else:
                log.warning("blessuresenschorsingen: skipped %s, unknown status %r", name,
                            status_text)  # fmt: skip
                continue
            reason = "suspension" if "Schorsing" in icons else reason_of(detail)
            out.append(
                Entry(
                    name=name,
                    club_code=self.CLUB_ALIASES.get(code, code) if code else None,
                    status=status,
                    reason=reason,
                    play_probability=None if prob is None else prob.quantize(Decimal("0.001")),
                    expected_return=day(ret, fmt="%d/%m/%y"),
                    detail=detail or None,
                    source_key=a["href"].rsplit("-", 1)[-1],
                )
            )
        return out


class FcUpdate(WebAvailability):
    """fcupdate.nl's Eredivisie list, read from its JSON-LD ItemList. Everyone listed is
    unavailable; "niet fit" reads as doubtful. A return date before the injury's own start
    ("Sinds") is a typo on the page (Schouten, 2026-09-25: since 04-04-2026, back
    03-01-2026) and reads as no date. Version 2: that check. Version 3: a name that starts
    a longer market name matches (`Players.match`). Version 4: a short first name that ends
    the market's ("Dele" for "Ayodele"). Version 5: names spelled without their letters,
    cut after three words, or one letter off in the player's own club (`match_name`)."""

    adapter = web.FCUPDATE
    version = 5
    source = provenance = "fcupdate"
    CLUBS: ClassVar[dict[str, str]] = {
        "ado": "ADO", "ajax": "AJA", "az": "AZ", "cambuur": "CAM", "excelsior": "EXC",
        "feyenoord": "FEY", "fortuna": "FOR", "go-ahead": "GAE", "groningen": "GRO",
        "heerenveen": "HEE", "heracles": "HER", "nac": "NAC", "nec": "NEC", "pec": "PEC",
        "psv": "PSV", "sparta-rotterdam": "SPA", "telstar": "TEL", "twente": "TWE",
        "fc-utrecht": "UTR", "volendam": "VOL", "willem-ii": "WIL",
    }  # fmt: skip
    DOUBTFUL = ("niet fit", "niet wedstrijdfit", "twijfel")

    def entries(self, body: bytes) -> list[Entry]:
        text = body.decode("utf-8", errors="replace")
        blocks = re.findall(r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>", text, re.S)
        items: list[dict] = []
        for block in blocks:
            try:
                data = json.loads(block)
            except json.JSONDecodeError:
                continue
            for node in data.get("@graph", [data]) if isinstance(data, dict) else []:
                if node.get("@type") == "ItemList":
                    items.extend(node.get("itemListElement", []))
        out = []
        for item in items:
            person = item.get("item") or {}
            description = (item.get("description") or "").strip()
            what = re.sub(r"\s*\(.*$", "", description).strip()
            team = (person.get("affiliation") or {}).get("@id", "")
            slug = team.rstrip("/").split("/")[-1].split("#")[0]
            back = re.search(r"Verwacht terug (\d{2}-\d{2}-\d{4})", description)
            since = re.search(r"Sinds (\d{2}-\d{2}-\d{4})", description)
            returns = day(back.group(1), fmt="%d-%m-%Y") if back else None
            started = day(since.group(1), fmt="%d-%m-%Y") if since else None
            if returns and started and returns < started:
                returns = None
            doubtful = any(k in what.lower() for k in self.DOUBTFUL)
            out.append(
                Entry(
                    name=person.get("name", "").strip(),
                    club_code=self.CLUBS.get(slug),
                    status="doubtful" if doubtful else "out",
                    reason=reason_of(what),
                    play_probability=None,
                    expected_return=returns,
                    detail=what.lower() or None,
                    source_key=(person.get("@id") or "").rsplit("/", 1)[-1].split("#")[0] or None,
                )
            )
        return [e for e in out if e.name]
