"""A user's team as Scorito shows it, from their own logged-in browser (design: "How the
app learns what friends actually submitted").

The bookmarklet reads Scorito's `teamselection` (the 18), `weekselection` (each player's
role code, the formation, the captain) and `matchofweekprediction`, and sends them
unparsed in one envelope. It arrives through the web app (the URL-fragment route,
proposal 8), a direct POST with an import token, or a paste. Like `raw_payload` for the
shared plane, every upload is stored as received (`team_sync`) before it is applied, so
a parser fix can re-apply it.

Applying a sync is idempotent:
- the 18 become a new roster version only when they changed;
- the round's selection is **submitted** (provisional) before the deadline and
  **locked** after it; sending the same thing again changes nothing else.

Scorito's role codes were never confirmed (T2): the code held by 11 players is the XI,
4 the bench, 3 the tribune, and the XI's positions must match `formation`. The old
Laravel copy format (squad and captain only) is accepted too.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from engine.ruleset import POSITIONS
from topscout.coach import teams
from topscout.core import models as m

FORMAT = "topscout-sync"
MAX_BYTES = 200_000
ROLE_BY_COUNT = {11: "xi", 4: "bench", 3: "tribune"}


class SyncError(ValueError):
    """A sync that can't be applied, in words the user may see."""


@dataclass
class Parsed:
    squad: list[int]  # Scorito contract ids (teamPlayerEnrichedId)
    market_round_id: int | None = None
    round_order: int | None = None
    roles: dict[int, str] | None = None  # contract id -> xi | bench | tribune
    formation: tuple[int, ...] | None = None  # starters DEF, MID, FWD
    captain: int | None = None
    prediction: dict[str, int] | None = None
    golden_subs_used: int | None = None
    notes: list[str] = field(default_factory=list)


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None and str(value).strip() != "" else None
    except (TypeError, ValueError):
        return None


def _formation(value: Any) -> tuple[int, ...] | None:
    if isinstance(value, dict):
        value = value.get("name") or value.get("formation")
    if isinstance(value, str) and re.fullmatch(r"\d-\d-\d", value.strip()):
        return tuple(int(x) for x in value.strip().split("-"))
    return None


def _prediction(data: Any) -> dict[str, int] | None:
    """The user's match-of-the-week score, from whatever shape Scorito uses: the first
    pair of integers under keys naming home and away (score or goals)."""
    if isinstance(data, list):
        data = data[0] if data else None
    if not isinstance(data, dict):
        return None
    home = away = None
    for key, value in data.items():
        k = key.lower()
        if isinstance(value, dict):
            nested = _prediction(value)
            if nested:
                return nested
        if not isinstance(value, int | float) or isinstance(value, bool):
            continue
        if home is None and "home" in k and ("score" in k or "goal" in k):
            home = int(value)
        elif away is None and "away" in k and ("score" in k or "goal" in k):
            away = int(value)
    if home is None or away is None or not (0 <= home <= 20 and 0 <= away <= 20):
        return None
    return {"home": home, "away": away}


def _golden_subs(data: Any) -> int | None:
    """Golden subs used this half: the number of substitutions Scorito lists."""
    if isinstance(data, dict):
        for key in ("substitutes", "substitutions", "items", "teamSelectionSubstitutes"):
            if isinstance(data.get(key), list):
                return len(data[key])
        return None
    return len(data) if isinstance(data, list) else None


def parse(body: dict[str, Any]) -> Parsed:
    if not isinstance(body, dict):
        raise SyncError("Onbekend formaat: verwacht een JSON-object.")
    if body.get("format") == FORMAT:
        team = body.get("team") or {}
        week = body.get("week") or {}
        squad = [i for i in (_int(x) for x in team.get("selectedTeamPlayerEnrichedIds") or []) if i]
        players = week.get("players") if isinstance(week, dict) else None
        if not squad and isinstance(players, list):
            squad = [i for i in (_int(p.get("teamPlayerEnrichedId")) for p in players) if i]
        parsed = Parsed(
            squad=squad,
            market_round_id=_int(week.get("marketRoundId")) or _int(body.get("marketRoundId")),
            round_order=_int(body.get("roundOrder")),
            formation=_formation(week.get("formation")),
            captain=_int(week.get("captainTeamPlayerEnrichedId")),
            prediction=_prediction(body.get("prediction")),
            golden_subs_used=_golden_subs(body.get("substitutes")),
        )
        if isinstance(players, list) and players:
            codes = {
                _int(p.get("teamPlayerEnrichedId")): p.get("type")
                for p in players
                if isinstance(p, dict)
            }
            counts = Counter(codes.values())
            if sorted(counts.values()) == [3, 4, 11] and set(codes) == set(squad):
                role_of = {code: ROLE_BY_COUNT[n] for code, n in counts.items()}
                parsed.roles = {cid: role_of[code] for cid, code in codes.items()}
            else:
                parsed.notes.append("opstelling niet herkend: alleen de selectie is opgeslagen")
    elif "selectedTeamPlayerEnrichedIds" in body:  # the Laravel exporter's copy format
        parsed = Parsed(
            squad=[i for i in (_int(x) for x in body["selectedTeamPlayerEnrichedIds"]) if i],
            market_round_id=_int(body.get("marketRoundId")),
            round_order=_int(body.get("marketRoundOrder")),
            captain=_int(body.get("captainTeamPlayerEnrichedId")),
        )
        parsed.notes.append("oud formaat: alleen selectie en kapitein")
    else:
        raise SyncError("Onbekend formaat: gebruik de TopScout-bookmarklet.")
    if len(set(parsed.squad)) != len(parsed.squad) or not parsed.squad:
        raise SyncError("De selectie is leeg of noemt een speler twee keer.")
    return parsed


def content_hash(body: dict[str, Any]) -> str:
    """The hash that makes a re-sent sync a duplicate: the client's timestamp is left out."""
    stable = {k: v for k, v in body.items() if k not in ("at", "sentAt")}
    blob = json.dumps(stable, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


@dataclass
class Applied:
    sync_id: int
    round: int
    status: str
    duplicate: bool
    roster_created: bool
    roles_known: bool
    notes: list[str]

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _round(session: Session, parsed: Parsed, now: datetime) -> m.Round:
    rnd = None
    if parsed.market_round_id:
        rnd = session.scalar(
            select(m.Round).where(m.Round.scorito_market_round_id == parsed.market_round_id)
        )
    if rnd is None and parsed.round_order:
        season = teams.current_season(session, now)
        if season is not None:
            rnd = session.scalar(
                select(m.Round).where(
                    m.Round.season_id == season.id, m.Round.number == parsed.round_order
                )
            )
    if rnd is None:
        rnd = teams.next_round(session, now)
    if rnd is None:
        raise SyncError("Geen speelronde gevonden voor deze opstelling.")
    return rnd


def store(session: Session, user_id: int, body: dict[str, Any], via: str, now: datetime):
    """Record the upload as received. Returns (team_sync, duplicate)."""
    parsed = parse(body)
    rnd = _round(session, parsed, now)
    team = teams.team_for(session, user_id, rnd.season_id)
    digest = content_hash(body)
    row = session.scalar(
        select(m.TeamSync).where(m.TeamSync.team_id == team.id, m.TeamSync.content_hash == digest)
    )
    if row is not None:
        row.last_seen_at = now
        return row, parsed, rnd, team, True
    row = m.TeamSync(
        user_id=user_id,
        team_id=team.id,
        via=via,
        content_hash=digest,
        body=body,
        round_id=rnd.id,
        received_at=now,
        last_seen_at=now,
    )
    session.add(row)
    session.flush()
    return row, parsed, rnd, team, False


def apply(session: Session, user_id: int, body: dict[str, Any], via: str, now: datetime) -> Applied:
    """Store and apply one sync. Raises `SyncError` (after recording why) when it can't
    be applied, e.g. a player the market data doesn't know yet."""
    row, parsed, rnd, team, duplicate = store(session, user_id, body, via, now)
    try:
        result = _apply(session, team, rnd, parsed, row, now, duplicate)
    except SyncError as exc:
        row.error = str(exc)
        raise
    row.error = None
    row.result = result.as_dict()
    team.last_synced_at = now
    return result


def _apply(session, team, rnd, parsed: Parsed, row, now, duplicate) -> Applied:
    ML = m.MarketListing
    by_contract = dict(
        session.execute(
            select(ML.scorito_contract_id, ML.player_id).where(
                ML.scorito_contract_id.in_(parsed.squad)
            )
        ).all()
    )
    unknown = [c for c in parsed.squad if c not in by_contract]
    if unknown:
        raise SyncError(
            f"{len(unknown)} speler(s) nog onbekend bij TopScout "
            f"(id {', '.join(map(str, unknown))}). "
            "De marktgegevens lopen achter; probeer het later opnieuw."
        )
    rules = teams.ruleset_for(session, rnd.season_id)
    players = [by_contract[c] for c in parsed.squad]
    listing = teams.listings_for(session, rnd.season_id, players, now)
    per_pos = Counter(listing[p].position for p in players if p in listing)
    if len(players) != rules.squad_size or per_pos != Counter(rules.positions):
        raise SyncError(
            f"Dit is geen geldige selectie ({len(players)} spelers; nodig: "
            + ", ".join(f"{n} {pos}" for pos, n in rules.positions.items())
            + ")."
        )
    roster, created = teams.commit_roster(
        session,
        team,
        players,
        source="import",
        effective_round=rnd.number,
        now=now,
        sync_id=row.id,
        golden_subs_used=parsed.golden_subs_used,
    )
    notes = list(parsed.notes)
    roles = None
    if parsed.roles:
        roles = {by_contract[c]: role for c, role in parsed.roles.items()}
        xi = [p for p, r in roles.items() if r == "xi"]
        shape = Counter(listing[p].position for p in xi)
        bounds = rules.formation_bounds
        legal = all(bounds[pos][0] <= shape[pos] <= bounds[pos][1] for pos in POSITIONS)
        if parsed.formation and tuple(shape[p] for p in ("DEF", "MID", "FWD")) != parsed.formation:
            legal = False
        if not legal:
            roles = None
            notes.append("opstelling past niet bij de formatie: alleen de selectie is opgeslagen")
    captain = by_contract.get(parsed.captain) if parsed.captain else None
    if roles and captain is not None and roles.get(captain) != "xi":
        notes.append("de kapitein staat niet in de basis")
    status = "submitted" if now < rnd.deadline_at else "locked"
    selection = session.scalar(
        select(m.RoundSelection).where(
            m.RoundSelection.team_id == team.id, m.RoundSelection.round_id == rnd.id
        )
    )
    if selection is None:
        selection = m.RoundSelection(
            user_id=team.user_id, team_id=team.id, round_id=rnd.id, status=status, updated_at=now
        )
        session.add(selection)
        session.flush()
    changed = _set_selection(session, selection, roster.id, roles, captain, parsed.prediction)
    if changed or selection.status != status or selection.sync_id != row.id:
        selection.status = status
        selection.source = "sync"
        selection.sync_id = row.id
        selection.scored_at = None
        selection.updated_at = now
        if status == "submitted":
            selection.submitted_at = now
        else:
            selection.locked_at = now
            selection.submitted_at = selection.submitted_at or now
    session.flush()
    return Applied(
        sync_id=row.id,
        round=rnd.number,
        status=status,
        duplicate=duplicate,
        roster_created=created,
        roles_known=roles is not None,
        notes=notes,
    )


def _set_selection(session, selection, roster_id, roles, captain, prediction) -> bool:
    """Write the lineup into the selection; True when anything changed."""
    old = dict(
        session.execute(
            select(m.RoundSelectionSlot.player_id, m.RoundSelectionSlot.role).where(
                m.RoundSelectionSlot.selection_id == selection.id
            )
        ).all()
    )
    new = roles or {}
    changed = (
        old != new
        or selection.roster_id != roster_id
        or selection.captain_player_id != captain
        or (prediction is not None and selection.prediction != prediction)
    )
    if old != new:
        session.execute(
            delete(m.RoundSelectionSlot).where(m.RoundSelectionSlot.selection_id == selection.id)
        )
        session.add_all(
            m.RoundSelectionSlot(selection_id=selection.id, player_id=p, role=r)
            for p, r in sorted(new.items())
        )
    selection.roster_id = roster_id
    selection.captain_player_id = captain
    if prediction is not None:
        selection.prediction = prediction
    session.flush()
    return changed
