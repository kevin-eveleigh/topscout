"""Fetch side of the ingest adapters: request builders and plain HTTP.

Importable without a database, so the residential agent can use it (an import-linter
contract enforces that). The parse side lives in `topscout.ingest.parsers`.
"""

from topscout.ingest.sources import scorito, web
from topscout.ingest.sources.base import Blocked, Fetched, FetchError, Request, fetch

# Which hosts may appear in a stored endpoint, per adapter: /ingest rejects anything else,
# so a leaked agent token can't plant payloads from arbitrary sites.
HOSTS: dict[str, frozenset[str]] = {
    **{a: scorito.HOSTS for a in scorito.ADAPTERS},
    web.BLESSURES: frozenset({"www.blessuresenschorsingen.nl"}),
    web.FCUPDATE: frozenset({"www.fcupdate.nl"}),
    web.SPORTSGAMBLER_LIST: frozenset({"www.sportsgambler.com"}),
    web.SPORTSGAMBLER_LINEUP: frozenset({"www.sportsgambler.com"}),
    web.ODDS_EVENTS: frozenset({"api.the-odds-api.com"}),
    web.ODDS_QUOTES: frozenset({"api.the-odds-api.com"}),
    web.FOTMOB_LEAGUE: frozenset({"www.fotmob.com"}),
    web.FOTMOB_MATCH: frozenset({"www.fotmob.com"}),
}

__all__ = ["HOSTS", "Blocked", "FetchError", "Fetched", "Request", "fetch", "scorito", "web"]
