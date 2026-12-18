"""Server-reachable sources: two structured injury lists, sportsgambler's lineups, the
odds API and FotMob's expected goals.

These run on the worker's scheduler (design: Constraints). The injury sites allow
crawling in robots.txt (checked 2026-09-23); one request per page per TTL keeps us
polite. FotMob is read from its public pages, which robots.txt allows (its /api/* is
disallowed and, since 2026-12-01, behind a Turnstile check): a finished match is fetched
twice, then never.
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
FOTMOB_LEAGUE = "fotmob.league"
FOTMOB_MATCH = "fotmob.match"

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
# Per-match team and player xG (Opta's model), from 2024-25 on (checked 2026-10-10).
# The pages embed the same JSON the API returned, in Next.js's __NEXT_DATA__ (2026-12-18).
FOTMOB_URL = "https://www.fotmob.com"
FOTMOB_EREDIVISIE = 57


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


def fotmob_season(year_start: int) -> str:
    return f"{year_start}/{year_start + 1}"


def fotmob_league(year_start: int) -> Request:
    """A season's match list: FotMob's match ids, kickoffs and whether each finished."""
    query = {"id": FOTMOB_EREDIVISIE, "season": fotmob_season(year_start)}
    url = f"{FOTMOB_URL}/leagues/{FOTMOB_EREDIVISIE}/fixtures/eredivisie"
    return Request(FOTMOB_LEAGUE, f"{url}?{urlencode({'season': query['season']})}", query)


def fotmob_match(match_id: int) -> Request:
    """One match: each team's xG, and each player's xG, xA and minutes."""
    return Request(FOTMOB_MATCH, f"{FOTMOB_URL}/match/{match_id}", {"match_id": match_id})
