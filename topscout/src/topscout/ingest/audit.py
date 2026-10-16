"""The signal audit (slice 6): how the injury and lineup sources did against who actually
played. Deterministic and repeatable: `topscout audit signals --since r8`.

- **Sources:** payloads, parse errors and the parser version per source.
- **Coverage (now):** names no market player matches (apart from players Scorito took
  off the market, listed on their own: nobody can pick them), players only one source
  lists, and clubs a source lists nobody from.
- **Accuracy (played rounds since `since`):** for every market player of a club that
  played, each source's statement standing at the round's deadline (what the advice
  used: listed, not voided by a match, `core.availability`), bucketed by status and play
  probability, against whether he started, came on or didn't play. The combined rule
  gets its own rows, and players nobody listed are the baseline.
- **Lineups:** the last predicted and confirmed lineup before kickoff against the actual
  starters, and when the confirmed one arrived: before kickoff, and before the T-30
  alert for the matches that kick off at the deadline.
- **Contradictions:** statuses a source flipped back to within a week, and availability
  alerts that reversed within 48 hours.

A round counts only once its appearances are in (the laptop agent fetches them), and only
when its deadline falls after `since` (`--since r8` is round 7's deadline: round 8 on). A
played match where a club has nobody with minutes yet is left out, as the model leaves it
out (Scorito fills the minutes in when it processes a match, sometimes a day or more later:
round 8, FEY-AZ, AJA-NEC and TEL-ADO), and the report names it.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import pairwise

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.core.availability import NO_LONGER_LISTED, effective
from topscout.ingest.parsers.availability import match_name, normalize

SOURCES = ("blessuresenschorsingen", "fcupdate", "scorito")
COMBINED = "combined"
FINAL_CALL = timedelta(minutes=30)
FLIP_WINDOW = timedelta(days=7)
ALERT_FLIP_WINDOW = timedelta(hours=48)


@dataclass(frozen=True)
class _St:
    player_id: int
    source: str
    status: str
    observed_at: datetime
    expected_return: object
    listed: bool
    play_probability: float | None


def _statements(session: Session, season_id: int, until: datetime) -> list[_St]:
    S = m.AvailabilitySignal
    rows = session.scalars(
        select(S)
        .where(S.season_id == season_id, S.player_id.is_not(None), S.observed_at <= until)
        .order_by(S.observed_at, S.id)
    )
    return [
        _St(
            r.player_id,
            r.source,
            r.status,
            r.observed_at,
            r.expected_return,
            r.detail != NO_LONGER_LISTED,
            None if r.play_probability is None else float(r.play_probability),
        )
        for r in rows
    ]


def bucket(s: _St | None, kickoff: datetime) -> str:
    if s is None:
        return "not listed"
    if s.status != "available" and s.expected_return and s.expected_return <= kickoff.date():
        return f"{s.status}, back by kickoff"
    if s.status == "doubtful":
        return f"doubtful {s.play_probability:.0%}" if s.play_probability else "doubtful (no %)"
    return "available (listed)" if s.status == "available" else s.status


# --- sources and coverage ----------------------------------------------------------------------


def sources(session: Session) -> list[dict]:
    R = m.RawPayload
    rows = session.execute(
        select(
            R.source,
            func.count(),
            func.max(R.fetched_at),
            func.max(R.last_seen_at),
            func.count().filter(R.parse_error.is_not(None)),
            func.max(R.parser_version),
        )
        .where(
            R.source.in_(("blessuresenschorsingen", "fcupdate", "scorito.availability"))
            | R.source.like("sportsgambler%")
        )
        .group_by(R.source)
        .order_by(R.source)
    ).all()
    return [
        {
            "source": s,
            "payloads": n,
            "last_changed": f,
            "last_seen": seen,
            "parse_errors": e,
            "parser": v,
        }
        for s, n, f, seen, e, v in rows
    ]


def coverage(session: Session, season_id: int, now: datetime) -> dict:
    S = m.AvailabilitySignal
    latest = session.scalars(
        select(S)
        .where(S.season_id == season_id)
        .distinct(S.source, S.subject)
        .order_by(S.source, S.subject, S.observed_at.desc(), S.id.desc())
    ).all()
    fresh = {}
    for r in latest:
        fresh[r.source] = max(fresh.get(r.source, r.last_seen_at), r.last_seen_at)
    current = [
        r
        for r in latest
        if r.detail != NO_LONGER_LISTED and r.last_seen_at >= fresh[r.source] - timedelta(hours=1)
    ]
    names = dict(session.execute(select(m.Player.id, m.Player.name)).all())
    clubs = dict(session.execute(select(m.Club.id, m.Club.name)).all())
    season_clubs = set(
        session.scalars(select(m.Fixture.home_club_id).where(m.Fixture.season_id == season_id))
    )
    off_market = _off_market(session, season_id, now)
    listed_by: dict[int, set[str]] = defaultdict(set)
    for r in current:
        if r.player_id is not None and r.status != "available":
            listed_by[r.player_id].add(r.source)
    out = {}
    for source in sorted(fresh):
        mine = [r for r in current if r.source == source]
        gone = {
            id(r): match_name(off_market, r.source_player_name, r.club_id)
            for r in mine
            if r.player_id is None
        }
        out[source] = {
            "listed": len(mine),
            "unmatched": sorted(
                f"{r.source_player_name} ({clubs.get(r.club_id, '?')})"
                for r in mine
                if r.player_id is None and gone[id(r)] is None
            ),
            "off_market": sorted(
                f"{names[gone[id(r)]]} ({clubs.get(r.club_id, '?')})"
                for r in mine
                if r.player_id is None and gone[id(r)] is not None
            ),
            "only_here": sorted(
                f"{names[r.player_id]} ({r.status})"
                for r in mine
                if r.player_id is not None
                and r.status != "available"
                and listed_by[r.player_id] == {source}
                and len(fresh) > 1
            ),
            "clubs_without": sorted(
                clubs[c] for c in season_clubs - {r.club_id for r in mine if r.club_id}
            ),
        }
    return out


def _off_market(session: Session, season_id: int, now: datetime) -> list:
    """Players listed this season with no open listing now: (id, name tokens, last club)."""
    L = m.MarketListing
    open_now = select(L.player_id).where(
        L.season_id == season_id, L.valid_from <= now, L.valid_to.is_(None) | (L.valid_to > now)
    )
    rows = session.execute(
        select(L.player_id, m.Player.name, L.club_id)
        .join(m.Player, m.Player.id == L.player_id)
        .where(L.season_id == season_id, L.player_id.not_in(open_now))
        .distinct(L.player_id)
        .order_by(L.player_id, L.valid_from.desc())
    ).all()
    return [(pid, normalize(name).split(), club) for pid, name, club in rows]


# --- accuracy against who played ----------------------------------------------------------------


def _played_rounds(session: Session, season_id: int, since: datetime) -> list[m.Round]:
    F, A, R = m.Fixture, m.Appearance, m.Round
    with_apps = select(A.fixture_id).distinct()
    return list(
        session.scalars(
            select(R)
            .where(
                R.season_id == season_id,
                R.deadline_at > since,
                R.id.in_(select(F.round_id).where(F.status == "played", F.id.in_(with_apps))),
            )
            .order_by(R.number)
        )
    )


def _without_minutes(session: Session, fixtures: list[m.Fixture]) -> set[tuple[int, int]]:
    """(fixture, club) of played matches where nobody of that club has minutes yet."""
    A = m.Appearance
    with_minutes = set(
        session.execute(
            select(A.fixture_id, A.club_id)
            .where(A.fixture_id.in_([f.id for f in fixtures]), A.minutes > 0)
            .distinct()
        ).all()
    )
    return {
        (f.id, c)
        for f in fixtures
        for c in (f.home_club_id, f.away_club_id)
        if (f.id, c) not in with_minutes
    }


def accuracy(session: Session, season_id: int, since: datetime) -> dict:
    """Rows per (source, bucket): players, started, came on, didn't play; plus which
    rounds were counted and which matches wait for their minutes."""
    F, A, L = m.Fixture, m.Appearance, m.MarketListing
    table: dict[tuple[str, str], Counter] = defaultdict(Counter)
    rounds = _played_rounds(session, season_id, since)
    waiting: list[int] = []
    for rnd in rounds:
        deadline = rnd.deadline_at
        fixtures = session.scalars(
            select(F).where(F.round_id == rnd.id, F.status == "played")
        ).all()
        pending = _without_minutes(session, fixtures)
        waiting += sorted({fid for fid, _ in pending})
        by_club = {
            c: f
            for f in fixtures
            for c in (f.home_club_id, f.away_club_id)
            if (f.id, c) not in pending
        }
        pool = session.execute(
            select(L.player_id, L.club_id).where(
                L.season_id == season_id,
                L.valid_from <= deadline,
                (L.valid_to.is_(None)) | (L.valid_to > deadline),
                L.club_id.in_(list(by_club)),
            )
        ).all()
        played = {
            (a.player_id, a.fixture_id): a
            for a in session.scalars(
                select(A).where(A.fixture_id.in_([f.id for f in fixtures]), A.minutes > 0)
            )
        }
        last_played = dict(
            session.execute(
                select(A.player_id, func.max(F.kickoff_at))
                .join(F, F.id == A.fixture_id)
                .where(A.minutes > 0, F.status == "played", F.kickoff_at < deadline)
                .group_by(A.player_id)
            ).all()
        )
        statements = _statements(session, season_id, deadline)
        views = {
            s: effective([x for x in statements if x.source == s], last_played) for s in SOURCES
        }
        views[COMBINED] = effective(statements, last_played)
        for pid, club in pool:
            f = by_club[club]
            a = played.get((pid, f.id))
            outcome = "none" if a is None else ("started" if a.started else "sub")
            for source, view in views.items():
                s = view.get(pid)
                if (
                    s is None
                    and source != COMBINED
                    and source not in {x.source for x in statements}
                ):
                    continue  # a source with no statements at all this round
                table[(source, bucket(s, f.kickoff_at))][outcome] += 1
    return {
        "rounds": [r.number for r in rounds],
        "waiting": waiting,
        "rows": [
            {
                "source": src,
                "bucket": b,
                "n": sum(c.values()),
                "started": c["started"],
                "sub": c["sub"],
                "none": c["none"],
            }
            for (src, b), c in sorted(table.items())
        ],
    }


# --- lineups ------------------------------------------------------------------------------------


def lineups(session: Session, season_id: int, since: datetime) -> list[dict]:
    F, A, Lu, Lp = m.Fixture, m.Appearance, m.Lineup, m.LineupPlayer
    rows = []
    rounds = [r.id for r in _played_rounds(session, season_id, since)]
    fixtures = session.scalars(
        select(F)
        .where(
            F.round_id.in_(rounds),
            F.status == "played",
            F.id.in_(select(A.fixture_id).distinct()),
        )
        .order_by(F.kickoff_at, F.id)
    ).all()
    pending = {fid for fid, _ in _without_minutes(session, list(fixtures))}
    for f in fixtures:
        if f.id in pending:
            continue
        starters = set(
            session.scalars(
                select(A.player_id).where(A.fixture_id == f.id, A.started, A.minutes > 0)
            )
        )
        deadline = session.scalar(select(m.Round.deadline_at).where(m.Round.id == f.round_id))
        row = {"fixture": f.id, "kickoff": f.kickoff_at, "first_match": f.kickoff_at == deadline}
        for kind in ("predicted", "confirmed"):
            versions = session.scalars(
                select(Lu)
                .where(Lu.fixture_id == f.id, Lu.kind == kind, Lu.observed_at < f.kickoff_at)
                .order_by(Lu.observed_at, Lu.id)
            ).all()
            if not versions:
                row[kind] = None
                continue
            last = versions[-1]
            named = session.execute(
                select(Lp.player_id).where(Lp.lineup_id == last.id, Lp.role == "starting")
            ).all()
            ids = {p for (p,) in named if p is not None}
            row[kind] = {
                "starters": len(named),
                "unmatched": len(named) - len(ids),
                "right": len(ids & starters),
                "first_seen_min": round(
                    (f.kickoff_at - versions[0].observed_at).total_seconds() / 60
                ),
                "versions": len(versions),
            }
            if kind == "confirmed" and deadline is not None:
                row[kind]["before_final_call"] = versions[0].observed_at <= deadline - FINAL_CALL
        rows.append(row)
    return rows


# --- contradictions -----------------------------------------------------------------------------


def contradictions(session: Session, season_id: int, since: datetime) -> dict:
    S, C = m.AvailabilitySignal, m.AvailabilityChange
    names = dict(session.execute(select(m.Player.id, m.Player.name)).all())
    history: dict[tuple[str, int], list[tuple[datetime, str]]] = defaultdict(list)
    for r in session.scalars(
        select(S)
        .where(S.season_id == season_id, S.player_id.is_not(None))
        .order_by(S.observed_at, S.id)
    ):
        history[(r.source, r.player_id)].append((r.observed_at, r.status))
    flips = []
    for (source, pid), seq in sorted(history.items()):
        back = sum(
            1
            for i in range(2, len(seq))
            if seq[i][0] >= since  # a flip that completes since then
            and seq[i][1] == seq[i - 2][1] != seq[i - 1][1]
            and seq[i][0] - seq[i - 2][0] <= FLIP_WINDOW
        )
        if back:
            flips.append(
                {
                    "source": source,
                    "player": names[pid],
                    "flips": back,
                    "statuses": " → ".join(s for _, s in seq),
                }
            )
    reversed_alerts = []
    changes = session.scalars(
        select(C).where(C.changed_at >= since).order_by(C.player_id, C.changed_at, C.id)
    ).all()
    for a, b in pairwise(changes):
        if (
            a.player_id == b.player_id
            and b.status == a.previous_status
            and b.changed_at - a.changed_at <= ALERT_FLIP_WINDOW
        ):
            reversed_alerts.append(
                {
                    "player": names[a.player_id],
                    "at": a.changed_at,
                    "went": f"{a.previous_status} → {a.status} → {b.status}",
                    "sources": f"{a.source} / {b.source}",
                }
            )
    return {"flips": flips, "reversed_alerts": reversed_alerts}


# --- the report ---------------------------------------------------------------------------------


def _match_names(session: Session, fixture_ids: list[int]) -> list[str]:
    clubs = dict(session.execute(select(m.Club.id, m.Club.name)).all())
    fixtures = [session.get(m.Fixture, i) for i in fixture_ids]
    return [f"{clubs[f.home_club_id]}–{clubs[f.away_club_id]}" for f in fixtures]


def run(session: Session, since: datetime, now: datetime) -> dict:
    season = session.scalar(
        select(m.Season)
        .join(m.Round)
        .where(m.Round.deadline_at <= now)
        .order_by(m.Round.deadline_at.desc())
        .limit(1)
    )
    acc = accuracy(session, season.id, since)
    return {
        "since": since,
        "now": now,
        "season": season.id,
        "sources": sources(session),
        "coverage": coverage(session, season.id, now),
        "accuracy": acc,
        "waiting": _match_names(session, acc["waiting"]),
        "lineups": lineups(session, season.id, since),
        "contradictions": contradictions(session, season.id, since),
    }


def _pct(k: int, n: int) -> str:
    return f"{k / n:.0%}" if n else "–"


def render(audit: dict) -> str:
    out = [
        "# Signal audit",
        "",
        f"Since {audit['since']:%Y-%m-%d %H:%M} UTC, run {audit['now']:%Y-%m-%d %H:%M} UTC. "
        "Regenerate with `topscout audit signals`.",
        "",
        "## Sources",
        "",
        "| Source | Payloads | Last changed | Last seen | Parse errors | Parser |",
        "|---|---|---|---|---|---|",
    ]
    for s in audit["sources"]:
        out.append(
            f"| {s['source']} | {s['payloads']} | {s['last_changed']:%m-%d %H:%M} | "
            f"{s['last_seen']:%m-%d %H:%M} | {s['parse_errors']} | {s['parser']} |"
        )
    out += ["", "## Coverage now", ""]
    for source, c in audit["coverage"].items():
        out.append(f"**{source}**: {c['listed']} listed.")
        for label, key in (
            ("Unmatched names", "unmatched"),
            ("Not on the market (Scorito took them off)", "off_market"),
            ("Only this source lists", "only_here"),
            ("Clubs with nobody listed", "clubs_without"),
        ):
            if c[key]:
                out.append(f"- {label} ({len(c[key])}): {', '.join(c[key])}")
        out.append("")
    acc = audit["accuracy"]
    out += ["## Accuracy at the deadline", ""]
    if not acc["rows"]:
        out += ["No played round with appearances since then yet.", ""]
    else:
        out += [
            f"Rounds {', '.join(map(str, acc['rounds']))}. Each market player of a club that "
            "played, by the statement standing at the round's deadline.",
            "",
        ]
        if audit["waiting"]:
            out += [
                f"Left out until Scorito fills in their minutes ({len(audit['waiting'])}): "
                f"{', '.join(audit['waiting'])}.",
                "",
            ]
        out += [
            "| Source | Statement | Players | Started | Came on | Didn't play |",
            "|---|---|---|---|---|---|",
        ]
        for r in acc["rows"]:
            n = r["n"]
            out.append(
                f"| {r['source']} | {r['bucket']} | {n} | {_pct(r['started'], n)} | "
                f"{_pct(r['sub'], n)} | {_pct(r['none'], n)} |"
            )
        out.append("")
    out += ["## Lineups", ""]
    rows = audit["lineups"]
    if not rows:
        out += ["No played match with appearances since then yet.", ""]
    else:
        for kind in ("predicted", "confirmed"):
            have = [r[kind] for r in rows if r[kind]]
            named = sum(x["starters"] for x in have)
            right = sum(x["right"] for x in have)
            unmatched = sum(x["unmatched"] for x in have)
            out.append(
                f"- **{kind}**: {len(have)} of {len(rows)} matches; "
                f"{_pct(right, named)} of named starters started "
                f"({unmatched} names unmatched)."
            )
        confirmed = [r["confirmed"] for r in rows if r["confirmed"]]
        if confirmed:
            leads = sorted(x["first_seen_min"] for x in confirmed)
            out.append(
                f"- Confirmed lineups first seen {leads[0]}–{leads[-1]} min before "
                f"kickoff (median {leads[len(leads) // 2]})."
            )
        first = [r for r in rows if r["first_match"]]
        if first:
            ok = sum(1 for r in first if r["confirmed"] and r["confirmed"]["before_final_call"])
            out.append(
                f"- Matches at the deadline: {ok} of {len(first)} had a confirmed "
                "lineup before the T-30 alert."
            )
        out.append("")
    con = audit["contradictions"]
    out += ["## Contradictions", ""]
    if not (con["flips"] or con["reversed_alerts"]):
        out += ["None.", ""]
    for f in con["flips"]:
        out.append(f"- {f['source']}: {f['player']} flipped back {f['flips']}× ({f['statuses']})")
    for a in con["reversed_alerts"]:
        out.append(
            f"- Alert reversed within 48 h: {a['player']} {a['went']} "
            f"({a['sources']}, {a['at']:%m-%d %H:%M})"
        )
    return "\n".join(out).rstrip() + "\n"
