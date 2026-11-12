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
from datetime import UTC, datetime, timedelta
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
        "news": {w: leaderboard(session, season.id, now, w) for w in WINDOWS},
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
    news = {
        w: [r for r in rows if r["scored"] or r["pending"]]
        for w, rows in audit.get("news", {}).items()
    }
    if any(news.values()):
        out += ["", "## News sources", "", f"Earliness clock: {EARLINESS_CLOCK}.", ""]
        for window, rows in news.items():
            if not rows:
                continue
            out += [
                f"**{window.capitalize()} window**",
                "",
                "| Source | Trust | Scored | Informative | Gain | First | Agreeing | Copies | "
                "Unknown baseline | Doubtful Brier | Warnings right/sent |",
                "|---|---|---|---|---|---|---|---|---|---|---|",
            ]
            for r in rows:
                brier = f"{r['brier']:.3f} (n={r['doubtful']})" if r["brier"] is not None else "–"
                out.append(
                    f"| {r['name']} | {r['trust']} | {r['scored']} | {r['informative']} | "
                    f"{r['gain']:+d} | {r['first']} | {r['agreeing']} | {r['copies']} | "
                    f"{r['unknown_baseline']} | {brier} | {r['warnings_right']}/"
                    f"{r['warnings_sent']} |"
                )
            out.append("")
    return "\n".join(out).rstrip() + "\n"


# --- news claims (slice 7): one outcome rule, scored per window against the baseline ---------
#
# `claim_outcome` is the one rule the feed's ✓/✗ (against a confirmed lineup) and the
# leaderboard (against who played) share (R19, R23, R24). A run of claims from one
# source about one player, match and kind is scored once per window: its correctness
# from its latest claim before the window closes, its earliness from its first, against
# what the injury sites and lineups had said at that claim's time (R9). The lineup window
# closes at the round's deadline, the captain window at the match's kickoff.
#
# "Before" and "at that claim's time" are our own clock, `available_at`: when the checked
# claim was in our hands, the clock the baseline's fetch times use too (R8, the owner,
# 2026-11-12). The page's published time only orders who said it first. On rounds 11-12
# the published clock gave the captain window 52 "early" calls that reached us after the
# confirmed lineup and 43 that reached us after kickoff.

SQUAD_STATES = ("start", "bench", "absent", "unknown", "not_starting")
OUTCOMES: dict[str, dict[str, str]] = {
    # value: squad -> right | wrong | undetermined (R23's table, R24's not_starting)
    "start": {"start": "right", "bench": "wrong", "absent": "wrong", "not_starting": "wrong"},
    "bench": {"start": "wrong", "bench": "right", "absent": "wrong"},
    "not_in_squad": {"start": "wrong", "bench": "wrong", "absent": "right"},
    "out": {"start": "wrong", "bench": "wrong", "absent": "right"},
    "available": {"start": "right", "bench": "right", "absent": "wrong"},
    "doubtful": {},  # never a hit or a miss: Brier only
}
INFORMATIVE = ("out", "bench", "not_in_squad")
WINDOWS = ("lineup", "captain")
EARLINESS_CLOCK = "when the claim was in our hands; published time only orders who said it first"
DOUBTFUL_START_RATE = 0.08  # rounds 8-9, until the audit has its own number


def claim_outcome(value: str, squad: str) -> str:
    return OUTCOMES.get(value, {}).get(squad, "undetermined")


def _side(f: m.Fixture, club_id: int) -> str:
    return "home" if f.home_club_id == club_id else "away"


@dataclass(frozen=True)
class LineupView:
    observed_at: datetime
    roles: dict[int, str]  # player -> starting | bench, this side
    bench_listed: bool


def lineup_views(session: Session, fixture_ids: list[int], kind: str) -> dict:
    """(fixture, side) -> every version of this kind, oldest first (any source)."""
    Lu, Lp = m.Lineup, m.LineupPlayer
    versions = session.scalars(
        select(Lu)
        .where(Lu.fixture_id.in_(fixture_ids), Lu.kind == kind)
        .order_by(Lu.observed_at, Lu.id)
    ).all()
    rows = defaultdict(list)
    for lid, side, role, pid in session.execute(
        select(Lp.lineup_id, Lp.side, Lp.role, Lp.player_id).where(
            Lp.lineup_id.in_([v.id for v in versions])
        )
    ):
        rows[lid].append((side, role, pid))
    out: dict[tuple[int, str], list[LineupView]] = defaultdict(list)
    for v in versions:
        for side in ("home", "away"):
            mine = [(role, pid) for s, role, pid in rows[v.id] if s == side]
            if sum(r == "starting" for r, _ in mine) < 8:  # this version doesn't cover the side
                continue
            flag = v.bench_listed_home if side == "home" else v.bench_listed_away
            listed = flag if flag is not None else any(r == "bench" for r, _ in mine)
            roles = {pid: r for r, pid in mine if pid is not None}
            out[(v.fixture_id, side)].append(LineupView(v.observed_at, roles, listed))
    return out


def lineup_squad(view: LineupView | None, player_id: int) -> str:
    """A confirmed lineup's verdict on one player: in the XI, on the bench, out of the
    squad only when the bench is listed (else not_starting), or unknown without one."""
    if view is None:
        return "unknown"
    role = view.roles.get(player_id)
    if role == "starting":
        return "start"
    if role == "bench":
        return "bench"
    return "absent" if view.bench_listed else "not_starting"


def played_squads(session: Session, fixtures: list[m.Fixture]) -> dict[tuple[int, int], str]:
    """(fixture, player) -> start | bench for a played match, from appearances of any
    minutes plus the confirmed bench, so an unused substitute is "bench" (R23). A player
    of a club whose match has its minutes in, and who is in neither, is absent; until
    then (`_without_minutes`), everyone of that club is unknown."""
    A = m.Appearance
    ids = [f.id for f in fixtures if f.status == "played"]
    out: dict[tuple[int, int], str] = {}
    for fid, pid, started in session.execute(
        select(A.fixture_id, A.player_id, A.started).where(A.fixture_id.in_(ids))
    ):
        out[(fid, pid)] = "start" if started else "bench"
    for (fid, _side), views in lineup_views(session, ids, "confirmed").items():
        for pid, role in views[-1].roles.items():
            if role == "bench":
                out.setdefault((fid, pid), "bench")
    return out


def outcome_after(session, claim_fixture: m.Fixture, club_id: int, player_id: int, ctx) -> str:
    if claim_fixture.status != "played" or (claim_fixture.id, club_id) in ctx["pending"]:
        return "unknown"
    return ctx["squads"].get((claim_fixture.id, player_id), "absent")


@dataclass
class _Run:
    source_id: int
    player_id: int
    club_id: int
    fixture: m.Fixture
    kind: str
    value: str
    first: m.NewsClaim
    last: m.NewsClaim
    window: str


@dataclass
class Scored:
    run: _Run
    outcome: str  # right | wrong | undetermined | unknown (not played yet)
    baseline: str  # same | otherwise | unknown, at the first claim's available_at
    no_injury_baseline: bool
    independence: str = "first"  # first | agreeing | copy
    started: bool | None = None

    @property
    def informative(self) -> bool:
        v = self.run.value
        return v in INFORMATIVE or (v == "start" and self.baseline == "otherwise")

    @property
    def early(self) -> bool:
        return self.baseline == "otherwise"


class Baseline:
    """What the injury sites and lineups had said by a given time, loaded once per season
    and evaluated in memory (the eng review's finding 12)."""

    def __init__(self, session: Session, season_id: int, fixtures: list[m.Fixture], until):
        statements = _statements(session, season_id, until)
        self.by_player: dict[int, list[_St]] = defaultdict(list)
        for s in statements:
            if s.source in SOURCES[:2]:  # the injury sites
                self.by_player[s.player_id].append(s)
        S = m.AvailabilitySignal
        # The clubs an injury site covers: those of the players it has listed this season.
        L = m.MarketListing
        self.covered = set(
            session.scalars(
                select(L.club_id)
                .distinct()
                .join(S, S.player_id == L.player_id)
                .where(
                    S.season_id == season_id, S.source.in_(SOURCES[:2]), L.season_id == season_id
                )
            )
        )
        F, A = m.Fixture, m.Appearance
        self.played: dict[int, list[datetime]] = defaultdict(list)
        for pid, kickoff in session.execute(
            select(A.player_id, F.kickoff_at)
            .join(F, F.id == A.fixture_id)
            .where(F.season_id == season_id, A.minutes > 0)
            .order_by(F.kickoff_at)
        ):
            self.played[pid].append(kickoff)
        ids = [f.id for f in fixtures]
        self.predicted = lineup_views(session, ids, "predicted")
        self.confirmed = lineup_views(session, ids, "confirmed")

    def injury(self, player_id: int, at: datetime) -> str | None:
        mine = [s for s in self.by_player.get(player_id, []) if s.observed_at <= at]
        last = max((k for k in self.played.get(player_id, []) if k < at), default=None)
        eff = effective(mine, {player_id: last} if last else {})
        s = eff.get(player_id)
        return s.status if s is not None and s.status != "available" else None

    def lineup_at(self, views, fixture: m.Fixture, club_id: int, at: datetime):
        mine = [
            v for v in views.get((fixture.id, _side(fixture, club_id)), []) if v.observed_at <= at
        ]
        return mine[-1] if mine else None

    def judge(self, value: str, player_id: int, club_id: int, fixture: m.Fixture, at: datetime):
        """(same | otherwise | unknown, no injury baseline) for a claim made at `at`."""
        if self.lineup_at(self.confirmed, fixture, club_id, at) is not None:
            return "same", False  # once a confirmed lineup is in, nothing is early
        pred_view = self.lineup_at(self.predicted, fixture, club_id, at)
        pred = None if pred_view is None else pred_view.roles.get(player_id, "")
        listed = pred_view is not None and pred_view.bench_listed
        covered = club_id in self.covered
        inj = self.injury(player_id, at) if covered else None
        if value in ("out", "doubtful", "available") and not covered:
            if value == "doubtful" or pred_view is None:
                return "unknown", True
            in_squad = pred in ("starting", "bench") or (pred == "" and not listed)
            if value == "out":
                return ("same" if pred == "" and listed else "otherwise"), True
            return ("same" if in_squad else "otherwise"), True
        if value == "out":
            return ("same" if inj == "out" else "otherwise"), False
        if value == "doubtful":
            return ("same" if inj == "doubtful" else "otherwise"), False
        if value == "available":
            return ("same" if inj is None else "otherwise"), False
        if pred_view is None:
            if value == "not_in_squad" and inj == "out":
                return "same", False
            return "unknown", False
        if value == "start":
            return ("same" if pred == "starting" else "otherwise"), False
        if value == "bench":
            if pred == "bench":
                return "same", False
            if pred == "" and not listed:
                return "unknown", False  # the prediction has no bench (R9)
            return "otherwise", False
        # not_in_squad
        if inj == "out" or (pred == "" and listed):
            return "same", False
        if pred == "" and not listed:
            return "unknown", False
        return "otherwise", False


def _runs(claims: list[m.NewsClaim], fixtures: dict[int, m.Fixture], deadlines) -> list[_Run]:
    groups: dict[tuple, list[m.NewsClaim]] = defaultdict(list)
    for c in claims:
        groups[(c.source_id, c.player_id, c.fixture_id, c.kind)].append(c)
    out = []
    for (source_id, player_id, fixture_id, kind), items in groups.items():
        f = fixtures[fixture_id]
        items.sort(key=lambda c: (c.ordering_at, c.id))
        for window, closes in (("lineup", deadlines.get(f.round_id)), ("captain", f.kickoff_at)):
            before = [c for c in items if closes is None or c.available_at < closes]
            if not before:
                continue
            last = before[-1]
            first = last
            for c in reversed(before):  # the run: consecutive claims with the last one's value
                if c.value != last.value:
                    break
                first = c
            out.append(
                _Run(source_id, player_id, last.club_id, f, kind, last.value, first, last, window)
            )
    return out


def score_claims(session: Session, season_id: int, now: datetime) -> list[Scored]:
    """Every source's runs this season, per window, scored where the match was played."""
    C, F, L = m.NewsClaim, m.Fixture, m.MarketListing
    claims = session.scalars(
        select(C)
        .join(F, F.id == C.fixture_id)
        .where(F.season_id == season_id, C.status != "held", C.available_at <= now)
    ).all()
    if not claims:
        return []
    fixtures = {
        f.id: f for f in session.scalars(select(F).where(F.id.in_({c.fixture_id for c in claims})))
    }
    deadlines = dict(
        session.execute(
            select(m.Round.id, m.Round.deadline_at).where(
                m.Round.id.in_({f.round_id for f in fixtures.values()})
            )
        ).all()
    )
    baseline = Baseline(session, season_id, list(fixtures.values()), now)
    played = [f for f in fixtures.values() if f.status == "played"]
    ctx = {
        "squads": played_squads(session, played),
        "pending": _without_minutes(session, played),
    }
    out: list[Scored] = []
    for run in _runs(claims, fixtures, deadlines):
        f = run.fixture
        # Unscorable: postponed, or he left the club before the match.
        if f.status == "postponed":
            continue
        club_then = session.scalar(
            select(L.club_id)
            .where(
                L.player_id == run.player_id,
                L.season_id == season_id,
                L.valid_from <= f.kickoff_at,
                L.valid_to.is_(None) | (L.valid_to > f.kickoff_at),
            )
            .limit(1)
        )
        if club_then is not None and club_then != run.club_id:
            continue
        squad = outcome_after(session, f, run.club_id, run.player_id, ctx)
        result = claim_outcome(run.value, squad) if squad != "unknown" else "unknown"
        base, no_inj = baseline.judge(
            run.value, run.player_id, run.club_id, f, run.first.available_at
        )
        started = None if squad == "unknown" else squad == "start"
        out.append(Scored(run, result, base, no_inj, started=started))
    # First, agreeing or a copy (R10): per player, match, value and window.
    by_call: dict[tuple, list[Scored]] = defaultdict(list)
    for s in out:
        by_call[(s.run.player_id, s.run.fixture.id, s.run.value, s.run.window)].append(s)
    for items in by_call.values():
        independent = []
        for s in items:
            if s.run.first.original_claim_id is not None:
                s.independence = "copy"
            else:
                independent.append(s)
        independent.sort(key=lambda s: (s.run.first.ordering_at, s.run.first.id))
        for s in independent[1:]:
            s.independence = "agreeing"
    return out


def warnings_sent(session: Session, season_id: int) -> list[dict]:
    """Every captain early warning sent, scored on its own (R14): its triggering claim was
    snapshotted at send time, and it was right when the captain didn't start."""
    N, F = m.Notification, m.Fixture
    rows = session.scalars(
        select(N).where(N.kind == "captain_news", N.sent_at.is_not(None)).order_by(N.sent_at)
    ).all()
    out = []
    for n in rows:
        snap = (n.context or {}).get("claim") or {}
        f = session.get(F, snap.get("fixture_id"))
        if f is None or f.season_id != season_id:
            continue
        a = session.scalar(
            select(m.Appearance).where(
                m.Appearance.fixture_id == f.id, m.Appearance.player_id == snap.get("player_id")
            )
        )
        if f.status != "played" or (f.id, snap.get("club_id")) in _without_minutes(session, [f]):
            right = None
        else:
            right = a is None or not a.started
        out.append({"source_id": snap.get("source_id"), "right": right, "sent_at": n.sent_at})
    return out


def leaderboard(
    session: Session, season_id: int, now: datetime, window: str = "lineup"
) -> list[dict]:
    """Per source, for one window: scored runs, informative ones with a known baseline,
    the gain over the baseline (right where it said otherwise, minus wrong there, minus
    wrong warnings in the captain window), first and agreeing calls, copies, exclusions,
    the doubtful Brier score and the warnings (DR15)."""
    scored = [s for s in score_claims(session, season_id, now) if s.run.window == window]
    warnings = warnings_sent(session, season_id) if window == "captain" else []
    p_doubtful = _doubtful_rate(session, season_id)
    rows = {}
    for src in session.scalars(select(m.NewsSource).order_by(m.NewsSource.name)):
        mine = [s for s in scored if s.run.source_id == src.id]
        done = [s for s in mine if s.outcome in ("right", "wrong")]
        counted = [
            s
            for s in done
            if s.informative and s.baseline != "unknown" and not s.no_injury_baseline
        ]
        gain = sum(1 if s.outcome == "right" else -1 for s in counted if s.early)
        mine_w = [w for w in warnings if w["source_id"] == src.id]
        wrong_w = sum(1 for w in mine_w if w["right"] is False)
        gain -= wrong_w
        doubtful = [s for s in mine if s.run.value == "doubtful" and s.started is not None]
        brier = (
            sum((p_doubtful - (1.0 if s.started else 0.0)) ** 2 for s in doubtful) / len(doubtful)
            if doubtful
            else None
        )
        useful = [s.run.first.ordering_at for s in counted if s.early and s.outcome == "right"]
        rows[src.id] = {
            "source_id": src.id,
            "name": src.name,
            "trust": src.trust,
            "scored": len(done),
            "informative": len(counted),
            "right": sum(s.outcome == "right" for s in done),
            "wrong": sum(s.outcome == "wrong" for s in done),
            "gain": gain,
            "first": sum(
                1 for s in counted if s.independence == "first" and s.early and s.outcome == "right"
            ),
            "agreeing": sum(1 for s in done if s.independence == "agreeing"),
            "copies": sum(1 for s in done if s.independence == "copy"),
            "unknown_baseline": sum(1 for s in done if s.informative and s.baseline == "unknown"),
            "no_injury_baseline": sum(1 for s in done if s.no_injury_baseline),
            "doubtful": len(doubtful),
            "brier": brier,
            "warnings_sent": len(mine_w),
            "warnings_right": sum(1 for w in mine_w if w["right"] is True),
            "last_useful": max(useful, default=None),
            "pending": sum(1 for s in mine if s.outcome == "unknown"),
        }
    return sorted(rows.values(), key=lambda r: (-r["gain"], -r["informative"], r["name"]))


def _doubtful_rate(session: Session, season_id: int) -> float:
    """How often an injury site's "doubtful" player started, to date (the Brier's p)."""
    rows = accuracy(session, season_id, datetime(2000, 1, 1, tzinfo=UTC))["rows"]
    doubtful = [r for r in rows if r["source"] == COMBINED and r["bucket"].startswith("doubtful")]
    n = sum(r["n"] for r in doubtful)
    return sum(r["started"] for r in doubtful) / n if n >= 10 else DOUBTFUL_START_RATE


def proposal(row: dict, min_claims: int | None, min_gain: float | None) -> str | None:
    """The trust rule's proposal for one window's row: trusted for a watched source that
    meets both thresholds, watch for a trusted one that has the sample and misses the
    gain; None without thresholds (DR16: "no criteria set")."""
    if min_claims is None or min_gain is None or row["trust"] == "dropped":
        return None
    enough = row["informative"] >= min_claims
    if row["trust"] == "watch" and enough and row["gain"] >= min_gain:
        return "trusted"
    if row["trust"] == "trusted" and enough and row["gain"] < min_gain:
        return "watch"
    return None
