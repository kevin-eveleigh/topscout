"""Projection model v1: a pure function from `FoldInputs` to per-round projections.

Open Question 3, answered by the owner on 2026-09-23: start simpler than the Laravel
model and let the backtest decide. For each player and each of his club's fixtures in a
target round:

    xp = p_start x points per start + p_sub x points per sub appearance

- **p_start, p_sub** come from his club's recent played matches during his current spell
  there (an absence counts as a match not played), weighted by recency and shrunk toward
  a price-implied prior for his position. Prior-season matches count as older ones.
- **Points per start / per sub appearance** are split into Scorito's point components
  (attack, clean sheet, goals conceded, result, the rest), each averaged over his own
  history and shrunk toward a price-implied prior for his position.
- **The fixture** (variant `fixture`, `odds`) scales each component by how this match
  compares with his club's average match: attack by expected goals for, clean sheets by
  the chance of conceding none, goals conceded by expected goals against, the result by
  the chance of a win. Club strengths come from a ridge-regularized Poisson fit on
  results before the cutoff; variant `odds` uses bookmaker odds fetched before the
  cutoff where they exist.
- **Availability and lineups** (live only: the 2025-26 folds have neither): the statement
  that counts comes from `core.availability`; a player reported out plays no part until
  his expected return; doubtful scales by the source's play probability; a confirmed
  lineup settles who starts; a predicted one moves p_start halfway toward it. These rules
  are pre-registered constants, unvalidated by the gate.

A round's xp is the sum over the club's fixtures in it, so blank and double rounds need
no special case. Everything iterates in sorted order: the same inputs give the same
output, bit for bit.
"""

from __future__ import annotations

import json
import math
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from importlib import resources

import numpy as np

from topscout.core.availability import effective
from topscout.projections.asof import (
    AppearanceRow,
    FixtureRow,
    FoldInputs,
    LineupEntry,
    Listing,
    Signal,
)

MODEL = "topscout-v1"
VARIANTS = ("base", "fixture", "odds")
PARTS = ("attack", "clean_sheet", "conceded", "result", "base")
POSITIONS = ("GK", "DEF", "MID", "FWD")
MAX_GOALS = 10
APPEARANCE_CV = 1.0


@dataclass(frozen=True)
class Params:
    variant: str = "fixture"
    # Usage (p_start, p_sub).
    usage_decay: float = 0.75  # weight of each older club match relative to the next
    usage_prior_matches: float = 2.0  # the price prior counts as this many matches
    # Fitted situation factors on the start and sub chances (slice 6, idea 7; live since
    # 2026-09-26): a file in topscout/projections/calibration/ (`topscout backtest
    # calibrate`). "" is v1 without them. The ideas that lost (docs/backtest.md) were
    # removed from the code after 2a450b6.
    calibration: str = ""
    prior_season_weight: float = 0.5  # a prior-season match counts this much
    # Points per start / per sub appearance.
    rate_prior_apps: float = 8.0  # the price prior counts as this many appearances
    # Club strengths.
    rating_half_life_days: float = 120.0
    rating_ridge: float = 4.0
    # Expected goals from FotMob (ideas 8 and 9, docs/backtest.md; 0 = v1 without them).
    # Idea 8: the ratings fit reads (1 - w) x goals + w x xG per side of a match.
    xg_weight: float = 0.0
    # Idea 9: an appearance's attack points count as (1 - v) x actual + v x expected
    # (c_goal x xG + c_assist x xA, fitted per position on this cutoff's data).
    attack_xg_weight: float = 0.0
    # Live-only adjustments (pre-registered, not gate-validated).
    doubtful_default: float = 0.5
    doubtful_horizon_days: int = 10
    predicted_start: float = 0.9
    predicted_not_start: float = 0.1
    confirmed_bench_sub: float = 0.4

    def __post_init__(self) -> None:
        if self.variant not in VARIANTS:
            raise ValueError(f"unknown variant {self.variant!r}; known: {VARIANTS}")

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class Projection:
    """One player in one round. `components` explains it: per fixture p_start, p_sub,
    points per start and the multipliers for attack, clean sheet, conceded and result
    (PARTS order); on the first target round also usage (matches seen, p_start, p_sub
    before availability and lineups) and points per start by part."""

    player_id: int
    round_number: int
    xp: float
    p_start: float
    p_play: float
    expected_minutes: float
    band: float
    components: dict = field(compare=False)


# --- small helpers ------------------------------------------------------------------------


def _parts(a: AppearanceRow) -> dict[str, float]:
    c = dict(a.components)
    if not c:  # no breakdown from Scorito: everything counts as base
        return {p: (float(a.points) if p == "base" else 0.0) for p in PARTS}
    return {p: float(c.get(p, 0)) for p in PARTS}


def _wls(x: list[float], y: list[float], w: list[float]) -> tuple[float, float] | None:
    """Weighted least squares y = a + b x; None when the sample can't support a slope."""
    if len(x) < 10 or sum(w) <= 0:
        return None
    xa, ya, wa = np.array(x), np.array(y), np.array(w)
    xm = float(np.average(xa, weights=wa))
    ym = float(np.average(ya, weights=wa))
    var = float(np.sum(wa * (xa - xm) ** 2))
    if var <= 1e-12:
        return ym, 0.0
    b = float(np.sum(wa * (xa - xm) * (ya - ym))) / var
    return ym - b * xm, b


def _attack_coefficients(pool: dict, by_player: dict) -> dict[str, tuple[float, float]]:
    """Per position, Scorito attack points per xG and per xA: least squares through the
    origin over this cutoff's appearances with FotMob numbers (idea 9)."""
    xtx: dict[str, np.ndarray] = {}
    xty: dict[str, np.ndarray] = {}
    for pid in sorted(pool):
        pos = pool[pid].position
        for fid in sorted(by_player.get(pid, {})):
            a = by_player[pid][fid]
            if a.minutes <= 0 or a.xg is None or a.xa is None:
                continue
            x = np.array([a.xg, a.xa])
            xtx[pos] = xtx.get(pos, np.zeros((2, 2))) + np.outer(x, x)
            xty[pos] = xty.get(pos, np.zeros(2)) + x * _parts(a)["attack"]
    out = {}
    for pos in sorted(xtx):
        if np.linalg.det(xtx[pos]) > 1e-9:
            c = np.linalg.solve(xtx[pos], xty[pos])
            out[pos] = (float(c[0]), float(c[1]))
    return out


def _price_m(price: int) -> float:
    return price / 1_000_000


# --- club strengths -------------------------------------------------------------------------


@dataclass(frozen=True)
class Ratings:
    clubs: tuple[int, ...]
    mu: float
    home: float
    attack: dict[int, float]
    defence: dict[int, float]

    def rates(self, home: int, away: int) -> tuple[float, float]:
        a, d = self.attack, self.defence
        lh = math.exp(self.mu + self.home + a.get(home, 0.0) - d.get(away, 0.0))
        la = math.exp(self.mu + a.get(away, 0.0) - d.get(home, 0.0))
        return lh, la


def fit_ratings(fixtures: list[FixtureRow], as_of: datetime, params: Params, current: int):
    """A ridge-regularized Poisson fit (Newton's method, fixed iterations: deterministic)."""
    played = [f for f in fixtures if f.played]
    clubs = tuple(sorted({c for f in played for c in (f.home_club_id, f.away_club_id)}))
    if not played:
        return Ratings(clubs, math.log(1.4), 0.0, {}, {})
    k = len(clubs)
    idx = {c: i for i, c in enumerate(clubs)}
    n_par = 2 + 2 * k  # mu, home, attack[k], defence[k]
    rows, goals, weights = [], [], []
    for f in played:
        age = (as_of - f.kickoff_at).total_seconds() / 86400
        w = 0.5 ** (age / params.rating_half_life_days)
        if f.season_id != current:
            w *= params.prior_season_weight
        h, a = idx[f.home_club_id], idx[f.away_club_id]
        gh, ga = float(f.home_score), float(f.away_score)
        if params.xg_weight and f.home_xg is not None and f.away_xg is not None:
            w_xg = params.xg_weight
            gh = (1 - w_xg) * gh + w_xg * f.home_xg
            ga = (1 - w_xg) * ga + w_xg * f.away_xg
        for scorer, conceder, is_home, g in ((h, a, 1.0, gh), (a, h, 0.0, ga)):
            x = np.zeros(n_par)
            x[0], x[1] = 1.0, is_home
            x[2 + scorer] = 1.0
            x[2 + k + conceder] = -1.0
            rows.append(x)
            goals.append(g)
            weights.append(w)
    X, y, w = np.array(rows), np.array(goals), np.array(weights)
    ridge = np.zeros(n_par)
    ridge[2:] = params.rating_ridge
    beta = np.zeros(n_par)
    beta[0] = math.log(max(0.5, float(np.average(y, weights=w))))
    for _ in range(25):
        lam = np.exp(X @ beta)
        grad = X.T @ (w * (y - lam)) - ridge * beta
        hess = (X * (w * lam)[:, None]).T @ X + np.diag(ridge)
        hess[0, 0] += 1e-9
        hess[1, 1] += 1e-9
        step = np.linalg.solve(hess, grad)
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-10:
            break
    attack = {c: float(beta[2 + i]) for c, i in idx.items()}
    defence = {c: float(beta[2 + k + i]) for c, i in idx.items()}
    return Ratings(clubs, float(beta[0]), float(beta[1]), attack, defence)


def _poisson(lam: float) -> np.ndarray:
    g = np.arange(MAX_GOALS + 1)
    return np.exp(-lam + g * math.log(max(lam, 1e-12)) - np.array([math.lgamma(i + 1) for i in g]))


def _win_prob(l_for: float, l_against: float) -> float:
    joint = np.outer(_poisson(l_for), _poisson(l_against))
    return float(np.tril(joint, -1).sum())


def _rates_from_odds(p_home: float, p_away: float) -> tuple[float, float] | None:
    """The Poisson rates whose win probabilities match the odds (a small Newton solve)."""
    if not (0.02 < p_home < 0.95 and 0.02 < p_away < 0.95):
        return None
    x = np.array([math.log(1.5), math.log(1.1)])
    target = np.array([p_home, p_away])

    def f(v: np.ndarray) -> np.ndarray:
        lh, la = math.exp(v[0]), math.exp(v[1])
        return np.array([_win_prob(lh, la), _win_prob(la, lh)]) - target

    for _ in range(40):
        fx = f(x)
        if float(np.max(np.abs(fx))) < 1e-7:
            break
        jac = np.zeros((2, 2))
        for j in range(2):
            d = np.zeros(2)
            d[j] = 1e-6
            jac[:, j] = (f(x + d) - fx) / 1e-6
        try:
            x = x - np.linalg.solve(jac, fx)
        except np.linalg.LinAlgError:
            return None
        x = np.clip(x, math.log(0.1), math.log(6.0))
    return (math.exp(x[0]), math.exp(x[1])) if float(np.max(np.abs(f(x)))) < 1e-4 else None


def odds_rates(inputs: FoldInputs) -> dict[int, tuple[float, float]]:
    """Per fixture: (home, away) goal rates from the latest h2h odds fetched before the
    cutoff, averaged over bookmakers after removing each one's margin."""
    latest: dict[tuple[int, str | None], dict[str, float]] = {}
    for o in inputs.odds:  # ordered by fetch time: later quotes overwrite earlier ones
        if o.market_type == "h2h" and o.side:
            latest.setdefault((o.fixture_id, o.bookmaker), {})[o.side] = o.decimal_odds
    probs: dict[int, list[tuple[float, float]]] = defaultdict(list)
    for (fixture_id, _), book in sorted(latest.items(), key=lambda kv: (kv[0][0], str(kv[0][1]))):
        home, away, draw = book.get("home"), book.get("away"), book.get("draw")
        if not (home and away and draw):
            continue
        inv = [1 / home, 1 / draw, 1 / away]
        s = sum(inv)
        probs[fixture_id].append((inv[0] / s, inv[2] / s))
    out = {}
    for fixture_id, ps in sorted(probs.items()):
        ph = sum(p[0] for p in ps) / len(ps)
        pa = sum(p[1] for p in ps) / len(ps)
        rates = _rates_from_odds(ph, pa)
        if rates:
            out[fixture_id] = rates
    return out


# The match-of-the-week pick's club strengths read xG at this weight (idea 8 for the pick
# only; owner, 2026-10-10, docs/backtest.md): live runs pass it to `fixture_rates`. The
# projections keep `Params.xg_weight` (0: idea 8 lost on the top-60 mean).
PICK_XG_WEIGHT = 0.8


def fixture_rates(inputs: FoldInputs, params: Params) -> dict[str, list]:
    """Expected goals (home, away) for every target-round fixture, with their source:
    bookmaker odds fetched before the cutoff where there are any, else the club-strength
    fit. Stored on live runs for the match-of-the-week pick; not read by the model."""
    targets = set(inputs.target_rounds)
    wanted = [
        f
        for f in sorted(inputs.fixtures, key=lambda f: (f.kickoff_at, f.id))
        if f.season_id == inputs.season_id and f.round_number in targets and not f.played
    ]
    if not wanted:
        return {}
    ratings = fit_ratings(list(inputs.fixtures), inputs.as_of, params, inputs.season_id)
    by_odds = odds_rates(inputs)
    out = {}
    for f in wanted:
        if f.id in by_odds:
            lh, la, source = *by_odds[f.id], "odds"
        else:
            lh, la, source = *ratings.rates(f.home_club_id, f.away_club_id), "ratings"
        out[str(f.id)] = [round(lh, 4), round(la, 4), source]
    return out


# --- the model ------------------------------------------------------------------------------


@dataclass
class _Usage:
    started: float = 0.0
    subbed: float = 0.0
    total: float = 0.0
    matches: int = 0
    # For the explanation only (never read by the model): this season's club matches,
    # newest first, as [fixture id, role S/I/-, weight], and the prior season's weighted
    # starts, subs and total.
    recent: list = field(default_factory=list)
    prior: list = field(default_factory=lambda: [0.0, 0.0, 0.0, 0])
    # This season's club matches in his spell, newest first: S started, I came on, U an
    # unused sub, A not in the matchday squad. Read by `situation`.
    states: list = field(default_factory=list)


def situation(states: list[str], position: str, price: int) -> list[str]:
    """The situation terms idea 7's factors are fitted on (docs/backtest.md), from his
    club matches this season, newest first (see `_Usage.states`)."""
    terms = [f"pos_{position}"]
    m = price / 1_000_000
    terms.append(
        "price_<1" if m < 1 else "price_1-2" if m < 2 else "price_2-3" if m < 3 else "price_3+"
    )
    if len(states) < 3:
        terms.append("few_matches")
    in_squad = next((i for i, x in enumerate(states) if x == "A"), len(states))
    absent = 0
    while in_squad + absent < len(states) and states[in_squad + absent] == "A":
        absent += 1
    if in_squad == 0 and absent:
        terms.append("out_1" if absent == 1 else "out_2-3" if absent <= 3 else "out_4+")
    elif in_squad in (1, 2) and absent >= 2:
        terms.append(f"back_{in_squad + 1}")
    if states and states[0] != "A":
        terms.append(f"last_{states[0]}")
    return terms


_CALIBRATIONS: dict[str, dict] = {}


def load_calibration(name: str) -> dict:
    if name not in _CALIBRATIONS:
        path = resources.files("topscout.projections") / "calibration" / name
        _CALIBRATIONS[name] = json.loads(path.read_text())
    return _CALIBRATIONS[name]


def _logit(p: float) -> float:
    p = min(1 - 1e-4, max(1e-4, p))
    return math.log(p / (1 - p))


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-z))


def calibrate(fit: dict, ps: float, pb: float, terms: list[str]) -> tuple[float, float]:
    """v1's start and sub chances through the fitted situation factors (idea 7)."""
    st, sb = fit["start"], fit["sub"]
    z = st["intercept"] + st["logit"] * _logit(ps) + sum(st["terms"].get(t, 0.0) for t in terms)
    ps2 = _sigmoid(z)
    q = pb / (1 - ps) if ps < 1 else 0.0
    z2 = sb["intercept"] + sb["logit"] * _logit(q) + sum(sb["terms"].get(t, 0.0) for t in terms)
    return ps2, (1 - ps2) * _sigmoid(z2)


def _latest_availability(inputs: FoldInputs) -> dict[int, Signal]:
    """The statement that counts per player (`core.availability`: blessuresenschorsingen
    leads, fcupdate fills, a match played since voids a statement)."""
    last_played: dict[int, datetime] = {}
    for a in inputs.appearances:
        if a.minutes > 0:
            last_played[a.player_id] = max(a.kickoff_at, last_played.get(a.player_id, a.kickoff_at))
    return effective(inputs.signals, last_played)


def _availability(s: Signal | None, kickoff: datetime, as_of: datetime, params: Params) -> float:
    """How much of his usage survives a source's statement for a match at `kickoff`.

    An expected return still ahead bounds the statement: after that date he counts as fit.
    On the day itself the statement stands: blessuresenschorsingen gives a doubtful
    player the date of the match he is doubtful for (2026-11-06: all 16 doubtful players,
    Brandt at 50% read as 97% to start). A return date already passed while the source
    still lists him means the return slipped: the statement holds for the next
    `doubtful_horizon_days`. Out with no return date holds for every target round, until a
    source says otherwise.
    """
    if s is None or s.status == "available":
        return 1.0
    returns = s.expected_return
    pending = returns is not None and returns > as_of.date()
    if pending and kickoff.date() > returns:
        return 1.0
    near = kickoff - as_of <= timedelta(days=params.doubtful_horizon_days)
    if not pending and not near and (s.status == "doubtful" or returns is not None):
        return 1.0
    if s.status == "out":
        return 0.0
    return s.play_probability if s.play_probability is not None else params.doubtful_default


def project(inputs: FoldInputs, params: Params | None = None) -> list[Projection]:
    params = params or Params()
    current = inputs.season_id
    as_of = inputs.as_of
    pool: dict[int, Listing] = {x.player_id: x for x in inputs.listings}

    fixtures = {f.id: f for f in inputs.fixtures}
    # A played match whose lineups aren't in yet says nothing about who plays: Scorito
    # fills the minutes when it processes a match, hours after the result (2026-10-11:
    # every starter of FOR-TWE read as unused until then). Never the case in 2024-25 or
    # 2025-26, so no backtest moves.
    lineups_in = {(a.fixture_id, a.club_id) for a in inputs.appearances if a.minutes > 0}
    club_matches: dict[int, list[FixtureRow]] = defaultdict(list)  # played, newest first
    for f in sorted(inputs.fixtures, key=lambda f: (f.kickoff_at, f.id), reverse=True):
        if f.played:
            for club in (f.home_club_id, f.away_club_id):
                if (f.id, club) in lineups_in:
                    club_matches[club].append(f)
    by_player: dict[int, dict[int, AppearanceRow]] = defaultdict(dict)
    for a in inputs.appearances:
        by_player[a.player_id][a.fixture_id] = a

    # 1. Usage: recency-weighted starts and sub appearances over his club's matches.
    usage: dict[int, _Usage] = {}
    for pid, listing in sorted(pool.items()):
        apps = by_player.get(pid, {})
        spell_start = listing.club_since
        elsewhere = [
            a.kickoff_at
            for a in apps.values()
            if a.season_id == current and a.club_id != listing.club_id and a.minutes > 0
        ]
        if elsewhere:  # he played for another club this season: his spell starts after
            spell_start = max(spell_start, max(elsewhere) + timedelta(seconds=1))
        u = _Usage()
        weight = 1.0
        for f in club_matches.get(listing.club_id, []):
            if f.season_id != current or f.kickoff_at < spell_start:
                continue
            a = apps.get(f.id)
            u.states.append(
                "A" if a is None else ("U" if a.minutes <= 0 else ("S" if a.started else "I"))
            )
            u.started += weight * bool(a and a.started and a.minutes > 0)
            u.subbed += weight * bool(a and not a.started and a.minutes > 0)
            u.total += weight
            u.matches += 1
            role = "-" if not (a and a.minutes > 0) else ("S" if a.started else "I")
            u.recent.append([f.id, role, round(weight, 4)])
            weight *= params.usage_decay
        # The prior season, as older matches: the club he played most for.
        prior_apps = [a for a in apps.values() if a.season_id != current]
        if prior_apps:
            counts: dict[int, int] = defaultdict(int)
            for a in prior_apps:
                counts[a.club_id] += a.minutes
            club = min(counts, key=lambda c: (-counts[c], c))
            first = min(a.kickoff_at for a in prior_apps if a.club_id == club)
            w = weight * params.prior_season_weight
            for f in club_matches.get(club, []):
                if f.season_id == current or f.kickoff_at < first:
                    continue
                a = apps.get(f.id)
                u.started += w * bool(a and a.started and a.minutes > 0)
                u.subbed += w * bool(a and not a.started and a.minutes > 0)
                u.total += w
                u.prior[0] += w * bool(a and a.started and a.minutes > 0)
                u.prior[1] += w * bool(a and not a.started and a.minutes > 0)
                u.prior[2] += w
                u.prior[3] += 1
                w *= params.usage_decay
        usage[pid] = u

    # 2. Price-implied usage priors per position (fitted on this cutoff's data only).
    start_prior: dict[str, tuple[float, float]] = {}
    sub_prior: dict[str, float] = {}
    for pos in POSITIONS:
        xs, ys, ws, subs = [], [], [], []
        for pid, listing in sorted(pool.items()):
            u = usage[pid]
            if listing.position != pos or u.matches < 3:
                continue
            xs.append(_price_m(listing.price))
            ys.append(u.started / u.total)
            ws.append(u.total)
            subs.append((u.subbed / u.total, u.total))
        fit = _wls(xs, ys, ws) or (float(np.average(ys, weights=ws)) if ys else 0.5, 0.0)
        start_prior[pos] = fit
        sub_prior[pos] = sum(s * w for s, w in subs) / sum(w for _, w in subs) if subs else 0.15

    def usage_prior(pid: int) -> tuple[float, float]:
        listing = pool[pid]
        a, b = start_prior[listing.position]
        return min(0.97, max(0.02, a + b * _price_m(listing.price))), sub_prior[listing.position]

    def p_usage(pid: int) -> tuple[float, float]:
        u = usage[pid]
        prior_start, prior_sub = usage_prior(pid)
        k = params.usage_prior_matches
        ps = (u.started + k * prior_start) / (u.total + k)
        pb = (u.subbed + k * prior_sub) / (u.total + k)
        return ps, min(pb, 1.0 - ps)

    # 3. Points per start / per sub appearance, by component, shrunk to a price prior.
    expected_attack = _attack_coefficients(pool, by_player) if params.attack_xg_weight else {}
    sums: dict[tuple[int, bool], dict[str, float]] = {}
    counts: dict[tuple[int, bool], float] = defaultdict(float)
    minutes: dict[tuple[int, bool], float] = defaultdict(float)
    for pid in sorted(pool):
        for fid in sorted(by_player.get(pid, {})):
            a = by_player[pid][fid]
            if a.minutes <= 0:
                continue
            w = 1.0 if a.season_id == current else params.prior_season_weight
            key = (pid, a.started)
            acc = sums.setdefault(key, dict.fromkeys(PARTS, 0.0))
            parts = _parts(a)
            coef = expected_attack.get(pool[pid].position)
            if coef and a.xg is not None and a.xa is not None:
                expected = coef[0] * a.xg + coef[1] * a.xa
                vw = params.attack_xg_weight
                parts["attack"] = (1 - vw) * parts["attack"] + vw * expected
            for part, v in parts.items():
                acc[part] += w * v
            counts[key] += w
            minutes[key] += w * a.minutes
    rate_prior: dict[tuple[str, bool, str], tuple[float, float]] = {}
    minute_prior: dict[tuple[str, bool], float] = {}
    for pos in POSITIONS:
        for started in (True, False):
            keys = [
                (pid, started)
                for pid, listing in sorted(pool.items())
                if listing.position == pos and counts.get((pid, started), 0) >= 3
            ]
            ws = [counts[k] for k in keys]
            xs = [_price_m(pool[k[0]].price) for k in keys]
            total = sum(ws)
            minute_prior[(pos, started)] = (
                sum(minutes[k] for k in keys) / total if total else (85.0 if started else 20.0)
            )
            for part in PARTS:
                ys = [sums[k][part] / counts[k] for k in keys]
                mean = sum(y * w for y, w in zip(ys, ws, strict=True)) / total if total else 0.0
                # Only per-start points get a price slope; sub appearances are too few.
                fit = _wls(xs, ys, ws) if started else None
                rate_prior[(pos, started, part)] = fit or (mean, 0.0)

    def rate_parts(pid: int, started: bool) -> dict:
        """Explanation only: appearances, own average and price prior per component."""
        listing, key = pool[pid], (pid, started)
        n = counts.get(key, 0.0)
        own, prior = {}, {}
        for part in PARTS:
            a, b = rate_prior[(listing.position, started, part)]
            pr = a + b * _price_m(listing.price)
            prior[part] = round(max(0.0, pr) if part != "conceded" else pr, 2)
            own[part] = round(sums[key][part] / n, 2) if key in sums and n else None
        return {"n": round(n, 2), "own": own, "prior": prior}

    def rates(pid: int, started: bool) -> tuple[dict[str, float], float]:
        listing = pool[pid]
        key = (pid, started)
        n = counts.get(key, 0.0)
        k = params.rate_prior_apps
        out = {}
        for part in PARTS:
            a, b = rate_prior[(listing.position, started, part)]
            prior = a + b * _price_m(listing.price)
            if part in ("attack", "clean_sheet", "result", "base"):
                prior = max(0.0, prior)
            own = sums[key][part] if key in sums else 0.0
            out[part] = (own + k * prior) / (n + k)
        mins = (minutes.get(key, 0.0) + k * minute_prior[(listing.position, started)]) / (n + k)
        return out, mins

    # 4. Fixture multipliers relative to the club's average match.
    ratings = None
    by_odds: dict[int, tuple[float, float]] = {}
    if params.variant in ("fixture", "odds"):
        ratings = fit_ratings(list(inputs.fixtures), as_of, params, current)
        if params.variant == "odds":
            by_odds = odds_rates(inputs)
    avg_cache: dict[int, tuple[float, float, float, float]] = {}

    def club_average(club: int) -> tuple[float, float, float, float]:
        """Mean (goals for, P(clean sheet), goals against, P(win)) over every opponent,
        home and away: the kind of match his history was earned in."""
        if club not in avg_cache:
            vals = []
            for opp in ratings.clubs:
                if opp == club:
                    continue
                for home in (True, False):
                    lh, la = ratings.rates(club, opp) if home else ratings.rates(opp, club)
                    lf, lg = (lh, la) if home else (la, lh)
                    vals.append((lf, math.exp(-lg), lg, _win_prob(lf, lg)))
            avg_cache[club] = tuple(float(np.mean([v[i] for v in vals])) for i in range(4))
        return avg_cache[club]

    def multipliers(club: int, f: FixtureRow) -> dict[str, float]:
        if ratings is None or club not in ratings.clubs or len(ratings.clubs) < 2:
            return dict.fromkeys(PARTS, 1.0)
        lh, la = by_odds.get(f.id) or ratings.rates(f.home_club_id, f.away_club_id)
        lf, lg = (lh, la) if club == f.home_club_id else (la, lh)
        af, acs, ag, aw = club_average(club)
        return {
            "attack": lf / af,
            "clean_sheet": math.exp(-lg) / acs,
            "conceded": lg / ag,
            "result": _win_prob(lf, lg) / aw if aw > 0 else 1.0,
            "base": 1.0,
        }

    # 5. Availability and lineups known at the cutoff.
    availability = _latest_availability(inputs)
    lineups: dict[int, dict[str, list[LineupEntry]]] = defaultdict(lambda: defaultdict(list))
    for e in inputs.lineups:
        lineups[e.fixture_id][e.source].append(e)

    def lineup_view(f: FixtureRow, club: int) -> tuple[str, dict[int, str]] | None:
        """The most authoritative lineup covering this club: confirmed before predicted,
        then the most recent. None when no lineup names at least 8 of its starters."""
        best = None
        for source in sorted(lineups.get(f.id, {})):
            entries = lineups[f.id][source]
            mine = {
                e.player_id: e.role
                for e in entries
                if pool.get(e.player_id) and pool[e.player_id].club_id == club
            }
            if sum(r == "starting" for r in mine.values()) < 8:
                continue
            kind, seen = entries[0].kind, entries[0].observed_at
            rank = (kind == "confirmed", seen)
            if best is None or rank > best[0]:
                best = (rank, kind, mine)
        return (best[1], best[2]) if best else None

    targets = set(inputs.target_rounds)
    round_fixtures: dict[int, list[FixtureRow]] = defaultdict(list)
    for f in sorted(fixtures.values(), key=lambda f: (f.kickoff_at, f.id)):
        if f.season_id == current and f.round_number in targets:
            round_fixtures[f.round_number].append(f)

    out: list[Projection] = []
    first = min(targets) if targets else None
    for pid, listing in sorted(pool.items()):
        base_start, base_sub = p_usage(pid)
        terms = situation(usage[pid].states, listing.position, listing.price)
        raw = (base_start, base_sub)
        if params.calibration:
            base_start, base_sub = calibrate(
                load_calibration(params.calibration), base_start, base_sub, terms
            )
        start_rates, start_mins = rates(pid, True)
        sub_rates, sub_mins = rates(pid, False)
        for rnd in sorted(targets):
            xp = ps_sum = pp_sum = mins = var = 0.0
            detail = []
            for f in round_fixtures.get(rnd, []):
                club = listing.club_id
                if club not in (f.home_club_id, f.away_club_id):
                    continue
                ps, pb = base_start, base_sub
                view = lineup_view(f, club)
                note = None
                if view and view[0] == "confirmed":
                    role = view[1].get(pid)
                    ps, pb = (
                        (1.0, 0.0)
                        if role == "starting"
                        else ((0.0, params.confirmed_bench_sub) if role == "bench" else (0.0, 0.0))
                    )
                    note = f"confirmed:{role or 'absent'}"
                else:
                    if view:
                        target = (
                            params.predicted_start
                            if view[1].get(pid) == "starting"
                            else params.predicted_not_start
                        )
                        ps = 0.5 * ps + 0.5 * target
                        pb = min(pb, 1.0 - ps)
                        note = f"predicted:{view[1].get(pid) or 'absent'}"
                    avail = _availability(availability.get(pid), f.kickoff_at, as_of, params)
                    ps, pb = ps * avail, pb * avail
                mult = multipliers(club, f)
                pts_start = sum(start_rates[p] * mult[p] for p in PARTS)
                pts_sub = sum(sub_rates[p] * mult[p] for p in PARTS)
                xp += ps * pts_start + pb * pts_sub
                ps_sum += ps
                pp_sum += ps + pb
                mins += ps * start_mins + pb * sub_mins
                # Whether he plays, plus the spread of one appearance's points: their SD
                # is about their mean (2025-26: SD 45 on a mean of 47 per start).
                mean = ps * pts_start + pb * pts_sub
                var += (1 + APPEARANCE_CV**2) * (ps * pts_start**2 + pb * pts_sub**2) - mean**2
                detail.append({
                    "fixture": f.id,
                    "p_start": round(ps, 3),
                    "p_sub": round(pb, 3),
                    "pts_start": round(pts_start, 1),
                    "mult": [round(mult[p], 3) for p in PARTS[:4]],
                    **({"lineup": note} if note else {}),
                })  # fmt: skip
            signal = availability.get(pid)
            out.append(
                Projection(
                    player_id=pid,
                    round_number=rnd,
                    xp=xp,
                    p_start=min(1.0, ps_sum),
                    p_play=min(1.0, pp_sum),
                    expected_minutes=mins,
                    band=math.sqrt(max(0.0, var)),
                    components={
                        "fixtures": detail,
                        # Round-independent: kept on the first target round only.
                        **(
                            {
                                "usage": [
                                    usage[pid].matches,
                                    round(base_start, 3),
                                    round(base_sub, 3),
                                ],
                                # Idea 7's inputs (the fitter reads them), and v1's own
                                # chances when fitted factors changed them.
                                "situation": terms,
                                **(
                                    {"uncalibrated": [round(raw[0], 4), round(raw[1], 4)]}
                                    if params.calibration
                                    else {}
                                ),
                                "per_start": [round(start_rates[p], 2) for p in PARTS],
                                "per_sub": [round(sub_rates[p], 2) for p in PARTS],
                                # How the numbers above were built (docs/web.md): the
                                # recency-weighted matches, the price priors, and each
                                # point type's own average against its prior.
                                "why": {
                                    "recent": usage[pid].recent[:12],
                                    "prior_season": [round(x, 3) for x in usage[pid].prior],
                                    "usage_prior": [round(x, 3) for x in usage_prior(pid)],
                                    "usage_k": params.usage_prior_matches,
                                    "decay": params.usage_decay,
                                    "totals": [
                                        round(usage[pid].started, 3),
                                        round(usage[pid].subbed, 3),
                                        round(usage[pid].total, 3),
                                    ],
                                    "rate_k": params.rate_prior_apps,
                                    # Idea 7: the fitted factors applied to the chances
                                    # the lines above build (coach/explain.py).
                                    **(
                                        {
                                            "situation": {
                                                "terms": terms,
                                                "calibration": params.calibration,
                                            }
                                        }
                                        if params.calibration
                                        else {}
                                    ),
                                    "start": rate_parts(pid, True),
                                    "sub": rate_parts(pid, False),
                                },
                            }
                            if rnd == first
                            else {}
                        ),
                        **({"availability": signal.status} if signal else {}),
                    },
                )
            )
    return out
