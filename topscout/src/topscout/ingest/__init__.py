"""Ingest (D4): raw payloads first, then versioned parsers.

- `sources`: the fetch side (request builders, plain HTTP). DB-free, so the residential
  agent can import it.
- `parsers`: raw bytes -> typed rows -> upserts with provenance, one per adapter.
- `service`: store, parse, reparse. `parity`: the ruleset check (D8).
"""
