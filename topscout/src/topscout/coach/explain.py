"""How a player's expected points were built, for the web app's "Hoe is dit berekend?"
(owner, 2026-09-25). Everything here is read back from the projection run's stored
explanation (`components["why"]`); nothing is recomputed differently from the model, and
a test rebuilds the model's numbers from the same data.

- Start and sub chance: his club's matches this season, newest first, each older one
  counting less; last season at half weight; and a price estimate that counts as a
  couple of matches. Then, when the run used them (idea 7, 2026-09-26), the factors
  fitted on history for his situation: whether he started, came on or was missing
  lately, the match back after an absence, his position and price.
- Points per start and per sub appearance, per point type: his own average blended
  with a price estimate that counts as a number of appearances, times this match's
  factor against his club's average match.
- The likely range: the model's own spread of outcomes (not playing, a substitute
  appearance or a start, each with its usual variation).
"""

from __future__ import annotations

import math
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.projections import model as v3

PARTS = ("attack", "clean_sheet", "conceded", "result", "base")
# Idea 7's situation terms as the page says them (position and price go unnamed).
SITUATION = {
    "last_S": "vorige wedstrijd in de basis",
    "last_I": "vorige wedstrijd ingevallen",
    "last_U": "vorige wedstrijd op de bank, niet ingevallen",
    "out_1": "vorige wedstrijd niet bij de selectie",
    "out_2-3": "2 à 3 wedstrijden niet bij de selectie",
    "out_4+": "4 of meer wedstrijden niet bij de selectie",
    "back_2": "2e wedstrijd terug na een afwezigheid",
    "back_3": "3e wedstrijd terug na een afwezigheid",
    "few_matches": "nog weinig wedstrijden dit seizoen",
}
APPEARANCE_CV = 1.0  # as in the model: one appearance's points vary about as much as their mean


def _blend(own: float | None, n: float, prior: float, k: float) -> float:
    return ((own or 0.0) * n + k * prior) / (n + k)


def _parts(block: dict, k: float, mult: list[float] | None) -> list[dict[str, Any]]:
    """One row per point type that can matter for him (own or estimated points)."""
    rows = []
    for i, part in enumerate(PARTS):
        own, prior = block["own"].get(part), block["prior"].get(part, 0.0)
        blended = _blend(own, block["n"], prior, k)
        if abs(blended) < 0.05 and not own:
            continue  # e.g. clean sheets for a forward
        factor = mult[i] if (mult and i < 4) else 1.0
        rows.append({
            "part": part, "own": own, "prior": prior, "blended": round(blended, 2),
            "factor": round(factor, 3), "value": round(blended * factor, 2),
        })  # fmt: skip
    return rows


def outcome_range(ps: float, pb: float, pts_start: float, pts_sub: float) -> tuple[float, float]:
    """The 10th and 90th percentile of the model's own spread for this round."""
    comps = [(1.0 - ps - pb, 0.0, 0.0), (ps, pts_start, abs(pts_start) * APPEARANCE_CV),
             (pb, pts_sub, abs(pts_sub) * APPEARANCE_CV)]  # fmt: skip

    def cdf(x: float) -> float:
        total = 0.0
        for w, mu, sd in comps:
            if w <= 0:
                continue
            total += w * (
                float(x >= mu) if sd == 0 else 0.5 * (1 + math.erf((x - mu) / (sd * 2**0.5)))
            )
        return total

    def quantile(q: float) -> float:
        lo, hi = -300.0, 600.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if cdf(mid) < q else (lo, mid)
        return hi

    # Floored at 0: the normal spread per appearance reaches slightly below zero, but a
    # negative round is rare, and not playing (0) is the real floor people recognize.
    return max(0, round(quantile(0.1))), max(0, round(quantile(0.9)))


def breakdown(session: Session, d: dict, club: str | None) -> dict[str, Any] | None:
    """The explanation for one player from a recommendation's stored detail entry."""
    why = d.get("why")
    fixtures = [f for f in d.get("fixtures", []) if isinstance(f, dict)]
    if not why or not fixtures:
        return None
    first = fixtures[0]
    mult = first.get("mult") or [1.0, 1.0, 1.0, 1.0]
    started, subbed, total = why["totals"]
    k = why["usage_k"]
    prior_start, prior_sub = why["usage_prior"]
    base_start = (started + k * prior_start) / (total + k)
    base_sub = min((subbed + k * prior_sub) / (total + k), 1.0 - base_start)
    raw_start, raw_sub = base_start, base_sub
    situation = why.get("situation")
    if situation:
        fit = v3.load_calibration(situation["calibration"])
        base_start, base_sub = v3.calibrate(fit, raw_start, raw_sub, situation["terms"])
    ps = first.get("p_start") if first.get("p_start") is not None else base_start
    pb = first.get("p_sub") if first.get("p_sub") is not None else base_sub
    per_start = _parts(why["start"], why["rate_k"], mult)
    per_sub = _parts(why["sub"], why["rate_k"], mult)
    pts_start = sum(r["value"] for r in per_start)
    pts_sub = sum(r["value"] for r in per_sub)
    normal = sum(r["blended"] for r in per_start)

    ids = [r[0] for r in why.get("recent", [])]
    clubs = dict(session.execute(select(m.Club.id, m.Club.short_name)).all())
    fx = (
        {f.id: f for f in session.scalars(select(m.Fixture).where(m.Fixture.id.in_(ids)))}
        if ids
        else {}
    )
    matches = []
    for fid, role, weight in why.get("recent", []):
        f = fx.get(fid)
        if f is None:
            continue
        home = clubs.get(f.home_club_id) == club
        matches.append({
            "kickoff_at": f.kickoff_at, "home": home, "role": role, "weight": weight,
            "opponent": clubs.get(f.away_club_id if home else f.home_club_id, "?"),
        })  # fmt: skip
    p_start_w, p_sub_w, p_total_w, p_matches = why["prior_season"]
    lo, hi = outcome_range(ps, pb, pts_start, pts_sub)
    return {
        "start_chance": round(ps, 3),
        "sub_chance": round(pb, 3),
        "base_start": round(base_start, 3),
        "base_sub": round(base_sub, 3),
        "pts_start": round(pts_start, 1),
        "pts_sub": round(pts_sub, 1),
        "normal_start": round(normal, 1),
        "range": [lo, hi],
        "decay": why["decay"],
        "matches": matches,
        "prior_season": (
            {
                "matches": p_matches,
                "starts": round(p_start_w, 2),
                "subs": round(p_sub_w, 2),
                "weight": round(p_total_w, 2),
            }
            if p_matches
            else None
        ),
        "price_prior": {"start": prior_start, "sub": prior_sub, "k": k},
        "weighted": {"starts": started, "subs": subbed, "total": total},
        "rate_k": why["rate_k"],
        "per_start": {"n": why["start"]["n"], "parts": per_start},
        "per_sub": {"n": why["sub"]["n"], "parts": per_sub},
        "situation": (
            {
                "raw_start": round(raw_start, 3),
                "raw_sub": round(raw_sub, 3),
                "labels": [SITUATION[t] for t in situation["terms"] if t in SITUATION],
            }
            if situation
            else None
        ),
    }
