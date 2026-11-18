"""Your team from screenshots of the Scorito app (owner, 2026-11-02: proposal C of the
"Selectie kiezen" canvas, squad and lineup). Friends who only use the app send the pitch
and the bench/stand; Haiku reads each player's tile, and the tiles are matched to the
market by surname, position and club. Nothing is stored here: the user checks the
result and saves it through `save`, and the images are never kept.

Spike, 2026-11-02, on the owner's two screenshots: 18 of 18 read and matched in 3 of 3
runs, with sections and captain, in 8-10 s for about $0.002. Three of the 18 surnames
were shared with another market player (Schouten, Edvardsen, van Bergen); the club in
bold, or the two clubs in the match, settles them."""

from __future__ import annotations

import difflib
import json
import logging
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import anthropic
from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import lineup, round_selection, selection, teams
from topscout.core import models as m
from topscout.ingest.news_llm import price

log = logging.getLogger(__name__)

TIMEOUT_S = 60.0
MAX_TOKENS = 4000
MEDIA_TYPES = ("image/png", "image/jpeg", "image/webp")
POSITION = {"K": "GK", "V": "DEF", "M": "MID", "A": "FWD"}
SECTIONS = ("basis", "bank", "tribune")

SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["round", "players"],
    "properties": {
        "round": {"anyOf": [{"type": "integer"}, {"type": "null"}]},
        "players": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["name", "position", "club", "match", "section", "captain"],
                "properties": {
                    "name": {"type": "string"},
                    "position": {"type": "string", "enum": list(POSITION)},
                    "club": {"type": "string"},
                    "match": {"type": "string"},
                    "section": {"type": "string", "enum": list(SECTIONS)},
                    "captain": {"type": "boolean"},
                },
            },
        },
    },
}

PROMPT = """These are screenshots of one team in the Scorito Eredivisie manager app. Each
player tile shows a surname, a position letter (K keeper, V verdediger, M middenvelder,
A aanvaller) and a match like "CAM - PSV" in which the player's own club is printed bold.
List every player whose name is readable, once each, even if he appears on more than one
screenshot: the name exactly as printed, the position letter, his club (the bold code),
the match as printed, the section (basis on the pitch, bank under "Bankspelers", tribune
under "Tribunespelers") and whether he is the captain (a C badge or the "Captain kiezen"
card). Skip shirts without a name. Also give the round number shown in the tabs. If the
screenshots don't show a Scorito team, return no players."""


class ReadError(Exception):
    """The screenshots couldn't be read; the message is for the user."""


@dataclass
class Read:
    round: int | None
    players: list[dict[str, Any]]
    input_tokens: int = 0
    output_tokens: int = 0


def client(api_key: str) -> Any:
    return anthropic.Anthropic(api_key=api_key, timeout=TIMEOUT_S, max_retries=1)


def read(api: Any, model: str, images: list[tuple[str, str]]) -> Read:
    """One call for all screenshots: `images` are (media type, base64 data)."""
    content: list[dict[str, Any]] = [
        {"type": "image", "source": {"type": "base64", "media_type": media, "data": data}}
        for media, data in images
    ]
    content.append({"type": "text", "text": PROMPT})
    try:
        res = api.messages.create(
            model=model,
            max_tokens=MAX_TOKENS,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}},
        )
    except anthropic.APIError as exc:
        log.warning("screenshot read failed: %s", exc)
        raise ReadError("Het lezen lukte nu niet. Probeer het zo nog eens.") from None
    if res.stop_reason != "end_turn":
        log.warning("screenshot read stopped: %s", res.stop_reason)
        raise ReadError("Het lezen lukte niet. Probeer het met andere screenshots.")
    text = next((b.text for b in res.content if b.type == "text"), "")
    try:
        out = json.loads(text)
    except ValueError:
        raise ReadError("Het lezen lukte niet. Probeer het met andere screenshots.") from None
    got = Read(out.get("round"), out.get("players") or [], res.usage.input_tokens,
               res.usage.output_tokens)  # fmt: skip
    log.info(
        "screenshot read: %d players, %d+%d tokens, $%s", len(got.players), got.input_tokens,
        got.output_tokens, price(model, got.input_tokens, got.output_tokens),
    )  # fmt: skip
    return got


def fold(s: str) -> str:
    """Chávez becomes chavez, G. Til becomes til."""
    plain = "".join(c for c in unicodedata.normalize("NFD", s) if not unicodedata.combining(c))
    words = plain.lower().replace("-", " ").split()
    while len(words) > 1 and words[0].endswith("."):
        words = words[1:]
    return " ".join(words)


@dataclass
class Candidate:
    player_id: int
    name: str
    club: str
    club_name: str
    position: str
    price: int


@dataclass
class Match:
    name: str  # as read
    position: str  # GK/DEF/MID/FWD
    club: str
    section: str
    captain: bool
    status: str  # ok | ambiguous | missing
    player: Candidate | None = None
    candidates: list[Candidate] = field(default_factory=list)


def market(session: Session, season_id: int, now: datetime) -> list[Candidate]:
    ML = m.MarketListing
    rows = session.execute(
        select(ML.player_id, m.Player.name, m.Player.display_name, m.Club.short_name,
               m.Club.name, ML.position, ML.price)
        .join(m.Player, m.Player.id == ML.player_id)
        .join(m.Club, m.Club.id == ML.club_id)
        .where(ML.season_id == season_id, ML.valid_from <= now,
               (ML.valid_to.is_(None)) | (ML.valid_to > now))
    )  # fmt: skip
    out = []
    for pid, name, display, club, club_name, position, cost in rows:
        out.append(Candidate(pid, display or name, club, club_name, position, cost))
    return out


def _named(players: list[Candidate], name: str) -> list[Candidate]:
    want = fold(name)
    return [p for p in players if fold(p.name) == want or fold(p.name).endswith(" " + want)]


def match_one(players: list[Candidate], tile: dict[str, Any]) -> Match:
    """Surname first, then position, then the bold club, else either club in the match.
    A misread surname gets a second chance among the club's players at that position."""
    position = POSITION.get(tile.get("position", ""), "")
    club = str(tile.get("club", "")).upper().strip()
    teams_in_match = {t.strip().upper() for t in str(tile.get("match", "")).split("-")}
    out = Match(
        name=str(tile.get("name", "")), position=position, club=club,
        section=tile.get("section") if tile.get("section") in SECTIONS else "basis",
        captain=bool(tile.get("captain")), status="missing",
    )  # fmt: skip
    named = _named(players, out.name)
    at = [p for p in named if p.position == position] or named
    pick = [p for p in at if p.club == club] or [p for p in at if p.club in teams_in_match] or at
    if not pick:
        same = [p for p in players if p.position == position and p.club == club]
        surnames = {fold(p.name).split(" ")[-1]: p for p in same}
        close = difflib.get_close_matches(fold(out.name).split(" ")[-1], surnames, n=3, cutoff=0.75)
        pick = [surnames[s] for s in close]
    if len(pick) == 1:
        out.status, out.player = "ok", pick[0]
    elif pick:
        out.status, out.candidates = "ambiguous", pick[:5]
    return out


@dataclass
class Result:
    round: int | None
    matches: list[Match]
    lineup_round: int | None  # the round the lineup can be saved for, else None
    lineup_note: str | None  # why there is no lineup to save


def match(session: Session, got: Read, now: datetime) -> Result:
    season = teams.current_season(session, now)
    if season is None:
        raise ReadError("Er is geen seizoen actief.")
    players = market(session, season.id, now)
    matches: list[Match] = []
    seen: set[int] = set()
    for tile in got.players:
        one = match_one(players, tile)
        if one.player is not None:
            if one.player.player_id in seen:
                continue  # the same player on two screenshots
            seen.add(one.player.player_id)
        matches.append(one)
    rules = teams.ruleset_for(session, season.id)
    counts = {s: sum(1 for x in matches if x.section == s) for s in SECTIONS}
    captains = [x for x in matches if x.captain and x.section == "basis"]
    shape = (counts["basis"], counts["bank"], counts["tribune"])
    note = None
    if got.round is None:
        note = "Op de screenshots staat geen ronde."
    elif not _enterable(session, season.id, got.round, now):
        note = f"Ronde {got.round} kun je (nog) niet invullen."
    elif shape != (rules.starters, rules.bench, rules.tribune):
        note = "Niet iedereen in basis, bank en tribune is te lezen."
    elif len(captains) != 1:
        note = "De kapitein is niet te lezen."
    return Result(got.round, matches, None if note else got.round, note)


def _enterable(session: Session, season_id: int, number: int, now: datetime) -> bool:
    """`lineup.round_of` without the team, which a new friend only gets on saving."""
    rnd = session.scalar(
        select(m.Round).where(m.Round.season_id == season_id, m.Round.number == number)
    )
    upcoming = teams.next_round(session, now)
    late = upcoming is not None and upcoming.season_id == season_id and number > upcoming.number
    return rnd is not None and rnd.deadline_at is not None and not late


def save(
    session: Session, user_id: int, player_ids: list[int], round_no: int | None,
    xi: list[int], bench: list[int], captain: int | None, now: datetime,
) -> m.TeamRoster:  # fmt: skip
    """The squad, and the round's lineup when there is one, in one go: the lineup is
    checked against these 18, not against the advice (which still has the old squad)."""
    roster, _ = selection.set_squad(session, user_id, player_ids, now)
    if round_no is not None:
        found = lineup.round_of(session, user_id, round_no, now)
        if found is None:
            raise lineup.LineupError(f"Ronde {round_no} kun je (nog) niet invullen.")
        team, rnd = found
        sel = round_selection.of(session, team.id, rnd.id)
        pred = sel.prediction if sel is not None else None  # not on the screenshots: keep it
        lineup.save(session, team, rnd, xi, bench, captain, pred, now, players=set(player_ids))
    return roster
