"""Opstellingsnieuws on Deze week (slice 7, docs/designs/news-layer.md DR1-DR13): what
the news sources report about the user's own players, by match.

- **Groups** (DR3, R16): before round N's deadline one group, round N; after it, the
  matches of round N not yet kicked off, then round N+1. A match's block leaves at its
  kickoff, the first group when the round's last match has kicked off.
- **Blocks** (DR2): one per player and match, newest report first. Per source and kind
  (availability, role) its latest claim; role claims before availability claims. Older
  claims a source replaced are history (DR5); a withdrawn claim keeps its line, struck,
  for the rest of the round, and an older one never takes its place.
- **Clash** (DR2, R27): two sources disagree on the same kind, or one has him out of the
  matchday squad (out, not in the squad) while another has him in it (start, bench, fit
  again). "Doubtful" never clashes with a role claim.
- **Confirmed lineup** (DR6, R19, R24): once in, the block says what it shows and each
  claim gets ✓ or ✗ from `audit.claim_outcome`, the leaderboard's own rule; a claim the
  lineup can't settle gets no mark.
- **Checked** (DR4, R25): the oldest last successful discovery among the sources, and
  whether a source or extraction is behind ("Niet alle bronnen bijgewerkt sinds …").

None of it changes a percentage or the advice (DR8).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.coach import teams
from topscout.core import models as m
from topscout.core.lineups import load as load_lineups
from topscout.core.lineups import side_of
from topscout.ingest import audit, freshness

OUTSIDE = {"out", "not_in_squad"}
INSIDE = {"start", "bench", "available"}


def clash(values: list[tuple[str, str]]) -> bool:
    """(kind, value) of the current claims: do sources disagree?"""
    for i, (kind_a, a) in enumerate(values):
        for kind_b, b in values[i + 1 :]:
            if a == b:
                continue
            if kind_a == kind_b:
                return True
            if "doubtful" in (a, b):
                continue  # uncertain by nature: no clash with a role claim
            if (a in OUTSIDE and b in INSIDE) or (b in OUTSIDE and a in INSIDE):
                return True
    return False


def _rounds(session: Session, now: datetime) -> list[tuple[m.Round, bool]]:
    """(round, ongoing): the round being played (deadline passed, a match still to come)
    and the next one."""
    out = []
    F, R = m.Fixture, m.Round
    ongoing = session.scalars(
        select(R)
        .where(
            R.deadline_at <= now,
            select(F.id).where(F.round_id == R.id, F.kickoff_at > now).exists(),
        )
        .order_by(R.deadline_at.desc())
        .limit(1)
    ).first()
    if ongoing is not None:
        out.append((ongoing, True))
    nxt = teams.next_round(session, now)
    if nxt is not None and (ongoing is None or nxt.id != ongoing.id):
        out.append((nxt, False))
    return out


def feed(
    session: Session, squad: list[int], info: dict[int, dict], now: datetime
) -> dict[str, Any]:
    status = freshness.news_status(session, now)
    out: dict[str, Any] = {
        "checked_at": status.checked_at,
        "stale": status.stale,
        "counts": {},
        "groups": [],
    }
    rounds = _rounds(session, now)
    if not squad or not rounds:
        return out
    F, C, S, A = m.Fixture, m.NewsClaim, m.NewsSource, m.NewsArticle
    fixtures = {
        f.id: f
        for f in session.scalars(
            select(F).where(F.round_id.in_([r.id for r, _ in rounds]), F.kickoff_at > now)
        )
        if f.status != "postponed"
    }
    if not fixtures:
        return out
    rows = session.execute(
        select(C, S, A.url)
        .join(S, S.id == C.source_id)
        .join(A, A.id == C.article_id)
        .where(
            C.player_id.in_(squad),
            C.fixture_id.in_(list(fixtures)),
            C.status.in_(("active", "superseded", "withdrawn")),
            S.trust != "dropped",
        )
        .order_by(C.ordering_at, C.id)
    ).all()
    if not rows:
        return out
    clubs = dict(session.execute(select(m.Club.id, m.Club.short_name)).all())
    lineups = load_lineups(session, list(fixtures))
    by_block: dict[tuple[int, int], list] = {}
    for claim, source, url in rows:
        by_block.setdefault((claim.player_id, claim.fixture_id), []).append((claim, source, url))
    blocks_by_round: dict[int, list[dict]] = {}
    for (pid, fid), items in by_block.items():
        f = fixtures[fid]
        latest: dict[tuple[int, str], tuple] = {}
        for item in items:
            claim = item[0]
            if claim.status != "superseded":
                latest[(claim.source_id, claim.kind)] = item  # later rows win
        shown = {id(v[0]) for v in latest.values()}
        confirmed = lineups.latest(fid, side_of(f, items[0][0].club_id), "confirmed")
        squad_state = confirmed.verdict(pid) if confirmed else None
        lines = []
        for claim, source, url in latest.values():
            mark = None
            if squad_state is not None and claim.status != "withdrawn":
                verdict = audit.claim_outcome(claim.value, squad_state)
                mark = verdict if verdict in ("right", "wrong") else None
            lines.append({
                "id": claim.id, "source": source.name, "trusted": source.trust == "trusted",
                "kind": claim.kind, "value": claim.value, "reason": claim.reason,
                "quote": claim.quote, "url": url, "at": claim.ordering_at,
                "withdrawn_at": claim.withdrawn_at if claim.status == "withdrawn" else None,
                "mark": mark,
            })  # fmt: skip
        lines.sort(key=lambda x: (x["kind"] != "role", -x["at"].timestamp()))
        history = [
            {"source": s.name, "kind": c.kind, "value": c.value, "reason": c.reason,
             "at": c.ordering_at}
            for c, s, _ in items
            if id(c) not in shown
        ]  # fmt: skip
        history.sort(key=lambda x: x["at"], reverse=True)
        standing = [(x["kind"], x["value"]) for x in lines if x["withdrawn_at"] is None]
        meta = info.get(pid, {"name": "?", "club": None})
        own = items[0][0].club_id
        other = f.away_club_id if f.home_club_id == own else f.home_club_id
        block = {
            "player_id": pid,
            "name": meta.get("name", "?"),
            "club": meta.get("club"),
            "fixture_id": fid,
            "opponent": clubs.get(other, "?"),
            "home": f.home_club_id == own,
            "kickoff_at": f.kickoff_at,
            "confirmed": squad_state,
            "clash": clash(standing),
            "claims": lines,
            "history": history,
            "newest_at": max(x["at"] for x in lines),
        }
        blocks_by_round.setdefault(f.round_id, []).append(block)
        if standing:
            out["counts"][str(pid)] = out["counts"].get(str(pid), 0) + len(standing)
    for rnd, ongoing in rounds:
        blocks = sorted(
            blocks_by_round.get(rnd.id, []), key=lambda b: (-b["newest_at"].timestamp(), b["name"])
        )
        if blocks:
            out["groups"].append({"round": rnd.number, "ongoing": ongoing, "blocks": blocks})
    return out
