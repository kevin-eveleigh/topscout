"""How a player's expected points were built, for the web app's "Hoe is dit berekend?"
(owner, 2026-09-25). The numbers are the projection's own explanation rebuilt step by
step (`projections.explanation.Explanation.calculation`, the same functions the model
projects with); this module adds what the page needs around them: the matches' dates
and opponents, and the situation in words.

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

from dataclasses import asdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from topscout.core import models as m
from topscout.projections.explanation import Explanation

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


def breakdown(
    session: Session, explanation: Explanation, club: str | None
) -> dict[str, Any] | None:
    """The page's explanation for one player, from the advice's copy of his projection's
    explanation (`Explanation.of_advice`). None when there is nothing to rebuild from."""
    calc = explanation.calculation()
    if calc is None:
        return None
    why = explanation.why
    ids = [fixture_id for fixture_id, _, _ in why.recent]
    clubs = dict(session.execute(select(m.Club.id, m.Club.short_name)).all())
    fx = (
        {f.id: f for f in session.scalars(select(m.Fixture).where(m.Fixture.id.in_(ids)))}
        if ids
        else {}
    )
    matches = []
    for fid, role, weight in why.recent:
        f = fx.get(fid)
        if f is None:
            continue
        home = clubs.get(f.home_club_id) == club
        matches.append({
            "kickoff_at": f.kickoff_at, "home": home, "role": role, "weight": weight,
            "opponent": clubs.get(f.away_club_id if home else f.home_club_id, "?"),
        })  # fmt: skip
    p_start_w, p_sub_w, p_total_w, p_matches = why.prior_season or (0.0, 0.0, 0.0, 0)
    prior_start, prior_sub = why.usage_prior
    started, subbed, total = why.totals
    return {
        "start_chance": calc.start_chance,
        "sub_chance": calc.sub_chance,
        "base_start": calc.base_start,
        "base_sub": calc.base_sub,
        "pts_start": calc.pts_start,
        "pts_sub": calc.pts_sub,
        "range": list(calc.range),
        "decay": why.decay,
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
        "price_prior": {"start": prior_start, "sub": prior_sub, "k": why.usage_k},
        "weighted": {"starts": started, "subs": subbed, "total": total},
        "rate_k": why.rate_k,
        "per_start": {"n": why.start.n, "parts": [asdict(r) for r in calc.per_start]},
        "per_sub": {"n": why.sub.n, "parts": [asdict(r) for r in calc.per_sub]},
        "situation": (
            {
                "raw_start": calc.raw_start,
                "raw_sub": calc.raw_sub,
                "labels": [SITUATION[t] for t in why.situation[0] if t in SITUATION],
            }
            if why.situation
            else None
        ),
    }
