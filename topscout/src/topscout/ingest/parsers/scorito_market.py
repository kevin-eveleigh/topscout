"""Clubs, players and the market: who is buyable, at what price, for which club.

Scorito's `teamplayerenriched` is already point-in-time: one contract row per price at
one club, with a start and (once superseded) an end. Each contract is one
`market_listing`, keyed on its contract id; Scorito closing a contract closes the
listing. Nothing is inferred from "absent this time". A player who leaves the market
simply has no open contract (Ueda, 2026-09-01).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import bindparam, select, update
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.ingest.parsers.base import (
    Context,
    ParseError,
    Parser,
    Report,
    id_map,
    need,
    season_for,
    upsert,
)
from topscout.ingest.parsers.scorito_game import _content
from topscout.ingest.sources import scorito, web
from topscout.ingest.sources.scorito import utc

POSITION = {1: "GK", 2: "DEF", 4: "MID", 8: "FWD"}
# The legacy import kept listing times to the second; Scorito sends milliseconds.
CLAIM_TOLERANCE = timedelta(seconds=1)


def position(code: Any) -> str:
    try:
        return POSITION[int(code)]
    except (KeyError, TypeError, ValueError) as exc:
        raise ParseError(f"unknown Scorito position {code!r}") from exc


class Teams(Parser):
    adapter = scorito.TEAMS
    version = 1
    followups = (scorito.PRICES,)

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _content(body)
        if not isinstance(data, list):
            raise ParseError("expected a list of teams")
        teams = [
            {
                "scorito_team_id": int(need(t, "Id")),
                "name": str(need(t, "Name")),
                "short_name": str(need(t, "NameShort")),
            }
            for t in data
            if int(t.get("Id") or 0) != 0  # Scorito lists an empty placeholder team
        ]
        if not teams:
            raise ParseError("no teams")
        return teams

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        upsert(session, m.Club, [{**t, **ctx.stamp()} for t in parsed], ["scorito_team_id"])
        return Report(counts={"clubs": len(parsed)})


class TeamPlayers(Parser):
    adapter = scorito.TEAM_PLAYERS
    version = 1
    followups = (scorito.PRICES, scorito.AVAILABILITY)

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _content(body)
        if not isinstance(data, list):
            raise ParseError("expected a list of team players")
        latest: dict[int, dict[str, Any]] = {}
        # A player who moved mid-season has one row per club: keep the newest.
        for row in sorted(data, key=lambda r: int(need(r, "Id"))):
            name = " ".join(
                part.strip() for part in (row.get("FirstName"), row.get("LastName")) if part
            )
            if not name:
                raise ParseError(f"team player {row.get('Id')} has no name")
            latest[int(need(row, "PlayerId"))] = {
                "scorito_player_id": int(row["PlayerId"]),
                "name": name,
                "display_name": name,
                "nationality": (row.get("NationalityCode") or None) and row["NationalityCode"][:8],
            }
        return list(latest.values())

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        upsert(session, m.Player, [{**p, **ctx.stamp()} for p in parsed], ["scorito_player_id"])
        return Report(counts={"players": len(parsed)})


class Prices(Parser):
    adapter = scorito.PRICES
    version = 1
    # The market pool the injury sites' names are matched against has changed.
    followup_any = (web.BLESSURES, web.FCUPDATE)

    def parse(self, body: bytes, params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _content(body)
        if not isinstance(data, list) or not data:
            raise ParseError("expected a non-empty list of contracts")
        contracts = []
        for c in data:
            price = int(need(c, "price"))
            if price <= 0:
                raise ParseError(f"contract {c.get('id')} has price {price}")
            contracts.append(
                {
                    "contract_id": int(need(c, "id")),
                    "team_player_id": int(need(c, "teamPlayerId")),
                    "player_id": int(need(c, "playerId")),
                    "team_id": int(need(c, "teamId")),
                    "position": position(need(c, "playerPosition")),
                    "price": price,
                    "start": utc(c.get("startDateTime")),
                    "end": utc(c.get("endDateTime")),
                }
            )
        return contracts

    def apply(self, session: Session, parsed, ctx: Context) -> Report:
        report = Report()
        season = season_for(session, ctx.params)
        players = id_map(session, m.Player.scorito_player_id)
        clubs = id_map(session, m.Club.scorito_team_id)
        rows = []
        for c in parsed:
            player, club = players.get(c["player_id"]), clubs.get(c["team_id"])
            if player is None or club is None:
                report.pending["player" if player is None else "club"] += 1
                continue
            if c["start"] is None or (c["end"] is not None and c["end"] <= c["start"]):
                report.counts["contracts_without_interval"] += 1
                continue
            rows.append(
                {
                    "scorito_contract_id": c["contract_id"],
                    "season_id": season.id,
                    "player_id": player,
                    "club_id": club,
                    "position": c["position"],
                    "price": c["price"],
                    "valid_from": c["start"],
                    "valid_to": c["end"],
                    "scorito_team_player_id": c["team_player_id"],
                    **ctx.stamp(),
                }
            )
        report.counts["claimed_legacy"] = self._claim_legacy(session, season.id, rows)
        upsert(session, m.MarketListing, rows, ["scorito_contract_id"])
        report.counts["listings"] = len(rows)
        report.counts["open_listings"] = sum(r["valid_to"] is None for r in rows)
        listed = {r["scorito_contract_id"] for r in rows}
        orphans = session.scalar(
            select(m.MarketListing.id)
            .where(
                m.MarketListing.season_id == season.id,
                m.MarketListing.valid_to.is_(None),
                m.MarketListing.scorito_contract_id.is_(None)
                | m.MarketListing.scorito_contract_id.not_in(listed),
            )
            .limit(1)
        )
        if orphans:
            report.notes.append("open listings exist that Scorito no longer lists; left as is")
        return report

    @staticmethod
    def _claim_legacy(session: Session, season_id: int, rows: list[dict[str, Any]]) -> int:
        """Give imported legacy listings their Scorito contract id, so the upsert updates
        them instead of adding a second listing for the same interval."""
        known = set(
            session.scalars(
                select(m.MarketListing.scorito_contract_id).where(
                    m.MarketListing.scorito_contract_id.is_not(None)
                )
            )
        )
        todo = [r for r in rows if r["scorito_contract_id"] not in known]
        if not todo:
            return 0
        legacy = session.execute(
            select(m.MarketListing.id, m.MarketListing.player_id, m.MarketListing.valid_from).where(
                m.MarketListing.season_id == season_id,
                m.MarketListing.scorito_contract_id.is_(None),
            )
        ).all()
        by_player: dict[int, list[tuple[int, Any]]] = {}
        for listing_id, player_id, valid_from in legacy:
            by_player.setdefault(player_id, []).append((listing_id, valid_from))
        claims, taken = [], set()
        for r in todo:
            for listing_id, valid_from in by_player.get(r["player_id"], []):
                if listing_id not in taken and abs(valid_from - r["valid_from"]) < CLAIM_TOLERANCE:
                    claims.append({"lid": listing_id, "cid": r["scorito_contract_id"]})
                    taken.add(listing_id)
                    break
        if claims:
            table = m.MarketListing.__table__  # Core executemany, not ORM bulk-by-PK
            session.execute(
                update(table)
                .where(table.c.id == bindparam("lid"))
                .values(scorito_contract_id=bindparam("cid")),
                claims,
            )
        return len(claims)
