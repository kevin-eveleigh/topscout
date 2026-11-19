"""A projection's explanation: how one player's expected points in one round were built.

The model writes one with every projection; a run stores it (`PlayerRoundProjection.
components`), and the advice keeps a smaller copy per player (`Recommendation.detail`).
This module is the only place that knows either stored shape and the only place the
model's last steps are written down:

- his start and sub chances: his own record pulled toward a price prior (`chances`), then
  the fitted situation factors (`calibrate`), then a predicted lineup (`predicted`);
- his points for an appearance in a match: his points per appearance by point type, each
  times that match's factor (`match_points`);
- the likely range of a round (`outcome_range`).

The model calls these to project. Everything read back afterwards (a guessed return in
the golden-sub calculator, the development metrics, the captain alert, "Hoe is dit
berekend?") asks an `Explanation`, so nothing is worked out a second way.

Writing: `Explanation(...).stored()`. Reading: `Explanation.of(components)` for a run's
row, `Explanation.of_advice(entry)` for the advice's copy. Reading never fails on an
older stored shape: what a row doesn't hold comes back as None or empty.

What is stored is rounded (chances to 3 decimals, points to 1 or 2), and what holds for
every round of a run (the `Basis` and the `Why`) is kept on its first target round only.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from importlib import resources
from typing import Any, Protocol

# Scorito's point types as the model groups them. A match scales the first four (attack
# by expected goals for, clean sheets by the chance of conceding none, goals conceded by
# expected goals against, the result by the chance of a win); "base" counts as it is.
PARTS = ("attack", "clean_sheet", "conceded", "result", "base")
FACTORS = PARTS[:4]
# One appearance's points vary about as much as their mean (2025-26: SD 45 on a mean of
# 47 per start).
APPEARANCE_CV = 1.0


# --- the model's last steps -----------------------------------------------------------------


def shrunk(own: float, weight: float, prior: float, k: float) -> float:
    """His own weighted total pulled toward a prior that counts as `k` more of the same:
    starts over club matches toward the price-implied start chance, points over
    appearances toward the price-implied points."""
    return (own + k * prior) / (weight + k)


def chances(
    started: float, subbed: float, total: float, prior_start: float, prior_sub: float, k: float
) -> tuple[float, float]:
    """Start and sub chance from his recency-weighted club matches and the price prior."""
    ps = shrunk(started, total, prior_start, k)
    pb = shrunk(subbed, total, prior_sub, k)
    return ps, min(pb, 1.0 - ps)


_CALIBRATIONS: dict[str, dict] = {}


def load_calibration(name: str) -> dict:
    if name not in _CALIBRATIONS:
        path = resources.files("topscout.projections") / "calibration" / name
        _CALIBRATIONS[name] = json.loads(path.read_text())
    return _CALIBRATIONS[name]


def logit(p: float) -> float:
    p = min(1 - 1e-4, max(1e-4, p))
    return math.log(p / (1 - p))


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-z))


def calibrate(fit: dict, ps: float, pb: float, terms: Sequence[str]) -> tuple[float, float]:
    """v1's start and sub chances through the fitted situation factors (idea 7)."""
    st, sb = fit["start"], fit["sub"]
    z = st["intercept"] + st["logit"] * logit(ps) + sum(st["terms"].get(t, 0.0) for t in terms)
    ps2 = _sigmoid(z)
    q = pb / (1 - ps) if ps < 1 else 0.0
    z2 = sb["intercept"] + sb["logit"] * logit(q) + sum(sb["terms"].get(t, 0.0) for t in terms)
    return ps2, (1 - ps2) * _sigmoid(z2)


class Nudge(Protocol):
    """How far a predicted lineup moves the start chance (`model.Params`)."""

    predicted_start: float
    predicted_not_start: float


def predicted(ps: float, pb: float, role: str | None, nudge: Nudge) -> tuple[float, float]:
    """A predicted lineup moves the start chance halfway toward what it says."""
    target = nudge.predicted_start if role == "starting" else nudge.predicted_not_start
    ps = 0.5 * ps + 0.5 * target
    return ps, min(pb, 1.0 - ps)


def match_points(rates: Sequence[float], factors: Sequence[float]) -> float:
    """His points for one appearance in a match: points per appearance by point type
    (PARTS order), each times the match's factor (FACTORS order; base counts as it is)."""
    return sum(rates[i] * (factors[i] if i < len(factors) else 1.0) for i in range(len(PARTS)))


def outcome_range(ps: float, pb: float, pts_start: float, pts_sub: float) -> tuple[float, float]:
    """The 10th and 90th percentile of the model's own spread for a round: not playing, a
    sub appearance or a start, each with its usual variation."""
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


# --- what is stored --------------------------------------------------------------------------


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


def _tuple(value: Sequence | None) -> tuple | None:
    return None if value is None else tuple(value)


@dataclass(frozen=True)
class LineupNote:
    """What a club's lineup said about him for a match, as the model used it:
    `confirmed` or `predicted`, and the lineup's verdict (core.lineups): `starting`,
    `bench`, `absent` or `not_starting` (runs before 2026-11-19 stored `absent` for both
    of the last two)."""

    text: str  # as stored: "confirmed:bench"

    @classmethod
    def of(cls, kind: str, role: str) -> LineupNote:
        return cls(f"{kind}:{role}")

    @property
    def kind(self) -> str:
        return self.text.partition(":")[0]

    @property
    def role(self) -> str:
        return self.text.partition(":")[2]


@dataclass(frozen=True)
class Match:
    """One of his club's matches in the round."""

    fixture_id: int
    p_start: float | None
    p_sub: float | None
    pts_start: float | None = None  # his points if he starts (not in the advice's copy)
    # This match against his club's average match, per point type in FACTORS order.
    factors: tuple[float, ...] | None = None
    note: LineupNote | None = None  # not in the advice's copy: see `Explanation.notes`

    def factor(self, part: str) -> float | None:
        return self.factors[FACTORS.index(part)] if self.factors else None

    def _stored(self) -> dict[str, Any]:
        return {
            "fixture": self.fixture_id,
            "p_start": _round(self.p_start, 3),
            "p_sub": _round(self.p_sub, 3),
            "pts_start": _round(self.pts_start, 1),
            "mult": None if self.factors is None else [round(x, 3) for x in self.factors],
            **({"lineup": self.note.text} if self.note else {}),
        }

    def _advice(self) -> dict[str, Any]:
        return {
            "id": self.fixture_id,
            "p_start": self.p_start,
            "p_sub": self.p_sub,
            "mult": None if self.factors is None else list(self.factors),
        }


@dataclass(frozen=True)
class Basis:
    """What holds for every round of a run: his chances before lineups and availability,
    and his points per appearance. Kept on the run's first target round only."""

    matches: int  # his club's matches this season the chances were built on
    p_start: float  # after the fitted situation factors, when the run used them
    p_sub: float
    per_start: tuple[float, ...] | None = None  # points per start by point type (PARTS)
    per_sub: tuple[float, ...] | None = None
    situation: tuple[str, ...] | None = None  # the terms the factors are fitted on
    uncalibrated: tuple[float, float] | None = None  # v1's own chances, when factors moved them

    def pts_sub(self, match: Match) -> float:
        """His points if he comes on in this match."""
        return match_points(self.per_sub, match.factors or ())

    def attack(self, match: Match, started: bool) -> float:
        """The attack points this match is expected to give him for an appearance."""
        return (self.per_start if started else self.per_sub)[0] * match.factors[0]

    def fit(self, match: Match, nudge: Nudge) -> float:
        """His expected points in this match as if he were fit: what the model gives when
        no source holds him back. A confirmed lineup stands (it was never scaled); a
        predicted one nudges the chances as it did in the run."""
        note = match.note
        if note is not None and note.kind == "confirmed":
            ps, pb = match.p_start, match.p_sub
        else:
            ps, pb = self.p_start, self.p_sub
            if note is not None and note.kind == "predicted":
                ps, pb = predicted(ps, pb, note.role, nudge)
        return ps * match.pts_start + pb * self.pts_sub(match)


@dataclass(frozen=True)
class Rates:
    """His points per start or per sub appearance by point type: his own average over `n`
    appearances (None: none yet) and the price-implied prior."""

    n: float
    own: Mapping[str, float | None]
    prior: Mapping[str, float]

    @classmethod
    def of(cls, stored: Mapping[str, Any] | None) -> Rates | None:
        if not stored:
            return None
        return cls(stored.get("n", 0.0), stored.get("own") or {}, stored.get("prior") or {})

    def _stored(self) -> dict[str, Any]:
        return {
            "n": round(self.n, 2),
            "own": {p: _round(v, 2) for p, v in self.own.items()},
            "prior": {p: round(v, 2) for p, v in self.prior.items()},
        }


@dataclass(frozen=True)
class Why:
    """What the numbers were built from, for "Hoe is dit berekend?": enough to rebuild
    his chances and his points per appearance (`Explanation.calculation`)."""

    # This season's club matches, newest first: (fixture id, role S/I/-, weight).
    recent: tuple[tuple[int, str, float], ...] = ()
    # Last season as older matches: weighted starts, subs and total, and how many.
    prior_season: tuple[float, float, float, int] | None = None
    usage_prior: tuple[float, float] | None = None  # price-implied start and sub chance
    usage_k: float | None = None  # ... counting as this many matches
    decay: float | None = None  # weight of each older match against the next
    totals: tuple[float, float, float] | None = None  # weighted starts, subs, matches
    rate_k: float | None = None  # the price prior counts as this many appearances
    start: Rates | None = None
    sub: Rates | None = None
    # The fitted situation factors the run applied: its terms and calibration file.
    situation: tuple[tuple[str, ...], str] | None = None

    @property
    def complete(self) -> bool:
        """Whether it holds everything the calculation is rebuilt from."""
        needed = (self.totals, self.usage_prior, self.usage_k, self.rate_k, self.start, self.sub)
        return all(x is not None for x in needed)

    @classmethod
    def of(cls, stored: Mapping[str, Any] | None) -> Why | None:
        if not stored:
            return None
        sit = stored.get("situation")
        return cls(
            recent=tuple(tuple(r) for r in stored.get("recent") or ()),
            prior_season=_tuple(stored.get("prior_season")),
            usage_prior=_tuple(stored.get("usage_prior")),
            usage_k=stored.get("usage_k"),
            decay=stored.get("decay"),
            totals=_tuple(stored.get("totals")),
            rate_k=stored.get("rate_k"),
            start=Rates.of(stored.get("start")),
            sub=Rates.of(stored.get("sub")),
            situation=(tuple(sit["terms"]), sit["calibration"]) if sit else None,
        )

    def _stored(self) -> dict[str, Any]:
        out: dict[str, Any] = {"recent": [list(r) for r in self.recent[:12]]}
        for key, value in (
            ("prior_season", self.prior_season),
            ("usage_prior", self.usage_prior),
            ("totals", self.totals),
        ):
            if value is not None:
                out[key] = [round(x, 3) for x in value]
        for key, value in (
            ("usage_k", self.usage_k),
            ("decay", self.decay),
            ("rate_k", self.rate_k),
        ):
            if value is not None:
                out[key] = value
        if self.situation is not None:
            terms, calibration = self.situation
            out["situation"] = {"terms": list(terms), "calibration": calibration}
        for key, rates in (("start", self.start), ("sub", self.sub)):
            if rates is not None:
                out[key] = rates._stored()
        return out


@dataclass(frozen=True)
class Part:
    """One point type's row in the page's table."""

    part: str
    own: float | None  # his own average
    prior: float  # the price estimate
    blended: float  # the two together
    factor: float  # this match against his normal one
    value: float  # blended x factor: what it is worth now


@dataclass(frozen=True)
class Calculation:
    """A player's round rebuilt from its `Why`, in the numbers the page shows."""

    raw_start: float  # v1's own chances, before the situation factors
    raw_sub: float
    base_start: float  # after them, before lineups and availability
    base_sub: float
    start_chance: float  # for this match
    sub_chance: float
    per_start: tuple[Part, ...]
    per_sub: tuple[Part, ...]
    pts_start: float
    pts_sub: float
    normal_start: float  # his points for a start in his normal match
    range: tuple[float, float]

    @property
    def vs_normal(self) -> float | None:
        """His points if he starts in this match against his normal match (the ±)."""
        return self.pts_start / self.normal_start - 1 if self.normal_start else None


def _parts(rates: Rates, k: float, factors: Sequence[float]) -> tuple[Part, ...]:
    """One row per point type that can matter for him (own or estimated points)."""
    rows = []
    for i, part in enumerate(PARTS):
        own, prior = rates.own.get(part), rates.prior.get(part, 0.0)
        blended = shrunk((own or 0.0) * rates.n, rates.n, prior, k)
        if abs(blended) < 0.05 and not own:
            continue  # e.g. clean sheets for a forward
        factor = factors[i] if i < len(factors) else 1.0
        rows.append(
            Part(part, own, prior, round(blended, 2), round(factor, 3), round(blended * factor, 2))
        )
    return tuple(rows)


@dataclass(frozen=True)
class Explanation:
    matches: tuple[Match, ...] = ()
    availability: str | None = None  # the status of the source statement that counted
    basis: Basis | None = None
    why: Why | None = None
    # The advice's copy keeps the lineup notes apart from the matches.
    advice_notes: tuple[LineupNote, ...] | None = None

    # --- reading ---

    @classmethod
    def of(cls, components: Mapping[str, Any] | None) -> Explanation:
        """From a run's stored row (`PlayerRoundProjection.components`) or the model's
        own output (`Projection.components`)."""
        c = components or {}
        usage = c.get("usage")
        basis = usage and Basis(
            matches=usage[0],
            p_start=usage[1],
            p_sub=usage[2],
            per_start=_tuple(c.get("per_start")),
            per_sub=_tuple(c.get("per_sub")),
            situation=_tuple(c.get("situation")),
            uncalibrated=_tuple(c.get("uncalibrated")),
        )
        return cls(
            matches=tuple(
                Match(
                    fixture_id=f.get("fixture"),
                    p_start=f.get("p_start"),
                    p_sub=f.get("p_sub"),
                    pts_start=f.get("pts_start"),
                    factors=_tuple(f.get("mult")),
                    note=LineupNote(f["lineup"]) if f.get("lineup") else None,
                )
                for f in c.get("fixtures") or ()
                if isinstance(f, Mapping)
            ),
            availability=c.get("availability") or None,
            basis=basis or None,
            why=Why.of(c.get("why")),
        )

    @classmethod
    def of_advice(cls, entry: Mapping[str, Any] | None) -> Explanation:
        """From the advice's copy for one player (`Recommendation.detail["players"]`)."""
        e = entry or {}
        return cls(
            matches=tuple(
                Match(
                    fixture_id=f.get("id"),
                    p_start=f.get("p_start"),
                    p_sub=f.get("p_sub"),
                    factors=_tuple(f.get("mult")),
                )
                for f in e.get("fixtures") or ()
                if isinstance(f, Mapping)  # the first advice rows held bare fixture ids
            ),
            availability=e.get("availability") or None,
            why=Why.of(e.get("why")),
            advice_notes=tuple(LineupNote(n) for n in e.get("lineup") or ()),
        )

    @property
    def notes(self) -> tuple[LineupNote, ...]:
        """What the lineups said, one per match that had one."""
        if self.advice_notes is not None:
            return self.advice_notes
        return tuple(m.note for m in self.matches if m.note)

    def match(self, fixture_id: int) -> Match | None:
        return next((m for m in self.matches if m.fixture_id == fixture_id), None)

    @property
    def single(self) -> Match | None:
        """His club's one match in the round; None in a blank or double round."""
        return self.matches[0] if len(self.matches) == 1 else None

    def calculation(self) -> Calculation | None:
        """His round rebuilt step by step from the `Why`, for his first match of the
        round. None when the run kept no `Why` for him (or an older, partial one) or his
        club has no match."""
        why = self.why
        if why is None or not self.matches or not why.complete:
            return None
        first = self.matches[0]
        factors = first.factors or (1.0, 1.0, 1.0, 1.0)
        raw_start, raw_sub = chances(*why.totals, *why.usage_prior, why.usage_k)
        base_start, base_sub = raw_start, raw_sub
        if why.situation:
            terms, calibration = why.situation
            base_start, base_sub = calibrate(
                load_calibration(calibration), raw_start, raw_sub, terms
            )
        ps = first.p_start if first.p_start is not None else base_start
        pb = first.p_sub if first.p_sub is not None else base_sub
        per_start = _parts(why.start, why.rate_k, factors)
        per_sub = _parts(why.sub, why.rate_k, factors)
        pts_start = sum(r.value for r in per_start)
        pts_sub = sum(r.value for r in per_sub)
        return Calculation(
            raw_start=round(raw_start, 3),
            raw_sub=round(raw_sub, 3),
            base_start=round(base_start, 3),
            base_sub=round(base_sub, 3),
            start_chance=round(ps, 3),
            sub_chance=round(pb, 3),
            per_start=per_start,
            per_sub=per_sub,
            pts_start=round(pts_start, 1),
            pts_sub=round(pts_sub, 1),
            normal_start=round(sum(r.blended for r in per_start), 1),
            range=outcome_range(ps, pb, pts_start, pts_sub),
        )

    # --- writing ---

    def stored(self) -> dict[str, Any]:
        """What a run stores with the projection."""
        out: dict[str, Any] = {"fixtures": [m._stored() for m in self.matches]}
        b = self.basis
        if b is not None:
            out["usage"] = [b.matches, round(b.p_start, 3), round(b.p_sub, 3)]
            if b.situation is not None:
                out["situation"] = list(b.situation)
            if b.uncalibrated is not None:
                out["uncalibrated"] = [round(x, 4) for x in b.uncalibrated]
            if b.per_start is not None:
                out["per_start"] = [round(x, 2) for x in b.per_start]
            if b.per_sub is not None:
                out["per_sub"] = [round(x, 2) for x in b.per_sub]
        if self.why is not None:
            out["why"] = self.why._stored()
        if self.availability:
            out["availability"] = self.availability
        return out

    def advice(self) -> dict[str, Any]:
        """What the advice keeps of it per player: enough for the week page and the
        calculation, without the run's own bookkeeping."""
        notes = [n.text for n in self.notes]
        return {
            **({"availability": self.availability} if self.availability else {}),
            **({"lineup": notes} if notes else {}),
            **({"why": self.why._stored()} if self.why is not None else {}),
            "fixtures": [m._advice() for m in self.matches],
        }
