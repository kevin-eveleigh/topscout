"""Server-reachable sources: two structured injury lists and the odds API.

These run on the worker's scheduler (design: Constraints). Both sites allow crawling in
robots.txt (checked 2026-09-23); one request per page per TTL keeps us polite.
"""

from __future__ import annotations

from urllib.parse import urlencode

from topscout.ingest.sources.base import Request

BLESSURES = "blessuresenschorsingen"
FCUPDATE = "fcupdate"
SPORTSGAMBLER_LIST = "sportsgambler.list"
SPORTSGAMBLER_LINEUP = "sportsgambler.lineup"
ODDS_EVENTS = "odds.events"
ODDS_QUOTES = "odds.quotes"

BLESSURES_URL = "https://www.blessuresenschorsingen.nl"
# The Eredivisie list, with a JSON-LD ItemList. (Laravel stored fcupdate's news homepage,
# which is headline prose, not a list.)
FCUPDATE_URL = (
    "https://www.fcupdate.nl/voetbalcompetities/nederland/eredivisie/schorsingen-blessures"
)
# Kickoff times two to three weeks ahead, predicted lineups, and confirmed lineups
# (with the bench) about an hour before kickoff. robots.txt allows /lineups/.
SPORTSGAMBLER_LIST_URL = "https://www.sportsgambler.com/lineups/football/netherlands-eredivisie/"
SPORTSGAMBLER_DETAIL_URL = "https://www.sportsgambler.com/lineups/lineups-load2.php"
ODDS_URL = "https://api.the-odds-api.com/v4"
ODDS_SPORT = "soccer_netherlands_eredivisie"


def blessures() -> Request:
    return Request(BLESSURES, BLESSURES_URL)


def fcupdate() -> Request:
    return Request(FCUPDATE, FCUPDATE_URL)


def sportsgambler_list() -> Request:
    return Request(SPORTSGAMBLER_LIST, SPORTSGAMBLER_LIST_URL)


def sportsgambler_lineup(sportsgambler_id: int, home: str, away: str, kickoff: str) -> Request:
    """One match's lineups. The params carry the match as the list named it, so the
    parser finds the fixture without the list."""
    return Request(
        SPORTSGAMBLER_LINEUP,
        f"{SPORTSGAMBLER_DETAIL_URL}?id={sportsgambler_id}",
        {"sportsgambler_id": sportsgambler_id, "home": home, "away": away, "kickoff": kickoff},
    )


def odds_events(api_key: str) -> Request:
    """Upcoming fixtures with kickoff times. The odds API documents /events as free of
    usage quota; it lists roughly the next round."""
    path = f"{ODDS_URL}/sports/{ODDS_SPORT}/events"
    query = {"dateFormat": "iso"}
    return Request(
        ODDS_EVENTS,
        f"{path}?{urlencode({**query, 'apiKey': api_key})}",
        {"sport": ODDS_SPORT, **query},
        public_url=f"{path}?{urlencode(query)}",
    )


def odds_quotes(api_key: str, event_ids: list[str], markets: str = "h2h,totals") -> Request:
    """Bookmaker prices. Costs quota: one credit per market per region."""
    path = f"{ODDS_URL}/sports/{ODDS_SPORT}/odds"
    query = {
        "regions": "eu",
        "markets": markets,
        "oddsFormat": "decimal",
        "dateFormat": "iso",
        "eventIds": ",".join(sorted(event_ids)),
    }
    return Request(
        ODDS_QUOTES,
        f"{path}?{urlencode({**query, 'apiKey': api_key})}",
        {"sport": ODDS_SPORT, **query},
        public_url=f"{path}?{urlencode(query)}",
    )
