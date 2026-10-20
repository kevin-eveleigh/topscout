"""Parse side of the ingest adapters: raw payload -> normalized rows (D4).

One parser per adapter key; `raw_payload.source` is that key. Bump a parser's
`version` whenever its output changes, then `topscout reparse --source <key>`.
"""

from __future__ import annotations

from topscout.ingest.parsers.availability import Blessures, FcUpdate, ScoritoAvailability
from topscout.ingest.parsers.base import Parser
from topscout.ingest.parsers.fotmob import FotmobLeague, FotmobMatch
from topscout.ingest.parsers.lineups import SportsgamblerLineup, SportsgamblerList
from topscout.ingest.parsers.news import NewsArticle, NewsListing
from topscout.ingest.parsers.odds import OddsEvents, OddsQuotes
from topscout.ingest.parsers.scorito_game import (
    GamePhases,
    MarketStructure,
    RoundEnriched,
    RoundMatches,
)
from topscout.ingest.parsers.scorito_market import Prices, TeamPlayers, Teams
from topscout.ingest.parsers.scorito_matches import Matches, MatchOverview, Points

PARSERS: dict[str, Parser] = {
    p.adapter: p
    for p in (
        MarketStructure(), GamePhases(), RoundEnriched(), RoundMatches(), Teams(),
        TeamPlayers(), Prices(), Matches(), MatchOverview(), Points(),
        ScoritoAvailability(), Blessures(), FcUpdate(), OddsEvents(), OddsQuotes(),
        SportsgamblerList(), SportsgamblerLineup(), FotmobLeague(), FotmobMatch(),
        NewsListing(), NewsArticle(),
    )
}  # fmt: skip
