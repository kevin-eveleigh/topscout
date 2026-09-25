# Projection gate: v3 model v1 against Laravel (slice 4)

Run on 2026-09-23 against the dev database (a copy of production's imported history).
Reproduce everything with the commands at the end.

## Verdict

**Current (gate run 20, after the Scorito backfill of 2024-25 and 2025-26): model v1
(`topscout-v1`, variant `fixture`) passes by 1,157 points, 27,574 against Laravel run
12's 26,417 (+4.38%), winning 20 of 29 folds; bootstrap 90% interval −362 to +2,718.**

Where the margin comes from: the same model without the 2024-25 season scores 26,120
(−297, −1.1%, a tie). So the margin is the extra season, which Laravel never had (its
database started at 2025-26). That data was available before every fold's deadline, so
it is a fair advantage of the new system, not leakage; like for like, the two models are
level.

The first reading (gate run 18, before the backfill) passed by 12 points (26,349 against
26,337, +0.05%, bootstrap −1,379 to +1,397): a tie.

## Model v2 (slice 6): how each idea is judged

Owner, 2026-09-25. A v2 idea replaces v1 only when it wins on both **low-noise
development metrics**, fixed before any idea was tried, and then scores **≥ v1 on the
gate** (a tie passes, as v1's own rule). Each idea is measured on its own and recorded
here, the losers too; the winners are gated once, together, and ship as one variant.

- **Start log loss** (lower is better): every market player whose club plays once in the
  fold's round, scored on whether he started. About 9,000 player-rounds.
- **Top-60 mean** (higher is better): the mean official points of the 60 highest-xp
  players per round, the metric v1 was tuned on.
- Reported, never deciding: the role log loss (started, came on, didn't play) and the
  calibration of p_start by band.

`uv run topscout backtest dev [--param name=value ...]` computes both for v1 and a
candidate on the 29 folds of run 12, in memory (nothing stored).

### Idea 1: the price estimate fades for the start chance

Pre-registered grid (2026-09-25, before any run): `usage_prior_fade` 0.1, 0.25, 0.5 and 1.0
(the prior counts 2 / (1 + fade × matches this season at his club); v1 is 0).

| fade | Start log loss | Top-60 mean | Role log loss | 10–30% band: predicted / actual | 70–90% band |
|---|---|---|---|---|---|
| 0 (v1) | 0.3886 | 54.24 | 0.6390 | 0.16 / 0.07 | 0.78 / 0.90 |
| 0.1 | 0.3604 | 54.84 | **0.6164** | 0.18 / 0.14 | 0.82 / 0.88 |
| **0.25** | **0.3575** | **55.04** | 0.6207 | 0.19 / 0.17 | 0.81 / 0.85 |
| 0.5 | 0.3606 | 54.83 | 0.6318 | 0.19 / 0.18 | 0.81 / 0.83 |
| 1.0 | 0.3676 | 54.85 | 0.6480 | 0.19 / 0.19 | 0.80 / 0.81 |

14,421 player-rounds, dev database, 2026-09-25. Every fade beats v1 on both deciding
metrics; **0.25 is best on both** (start log loss −8%, top-60 mean +0.8 points) and is
the candidate for the combined v2 gate run. v1 squeezed start chances toward the middle
(its 10–30% band started 7%, its 70–90% band 90%): the price prior never let a record
speak. Too strong a fade over-trusts few matches again (1.0: its 0–10% band starts 4%).
The role log loss favours a lighter fade (the sub chance shares the prior); it doesn't
decide, and the sub chance is idea 3.

## What the gate measures (owner, 2026-09-23)

- **Folds**: the 29 folds of imported Laravel backtest run 12 (2025-26 rounds 6–34), all
  cleared by the leakage audit. Each fold is cut at its round's deadline.
- **Picks**: the engine's round draft (the best 18 under the 2025-26 budget, max 4 per
  club, its best XI, bench and captain), solved once on Laravel's xp and once on v3's,
  from the same pool: the market listed at the deadline.
- **Score**: official Scorito points of that round. Starters 100%, bench 50%, captain ×2
  (×3 in rounds 10, 17, 28 and 34). A player who didn't play scores 0.
- **Rule**: v3 passes when its total is ≥ Laravel's. A tie passes. The bootstrap, folds
  won and lost, and Laravel's own D46 metrics are reported but never decide.
- **Baseline**: run 12, the final Laravel code (owner's choice over "best of 12"; run 10
  scores 26,469 and would be the stricter bar).

## Step 1: the harness reproduces Laravel's recorded metric

Laravel's runs record its own D46 gate: MAE ratio and top-100 Spearman on per-player
totals over the folds, for players with ≥ 450 minutes. `topscout backtest reproduce`
recomputes it from the imported projections and outcomes.

| | Sample | Spearman | MAE |
|---|---|---|---|
| All 12 runs, 348 folds | exact | exact | **exact (6 decimals)** |

One detail makes that exact. Scorito never scored 15 appearances in the Laravel folds (no
official points rows for those players in those matches, not even under another id;
checked against Scorito's `matchplayerpoints` on 2026-09-23). Laravel computed its own
points for them; TopScout keeps the official data (no points, so 0: what a manager who
fielded them actually got). Laravel's 15 values ship in
`topscout/legacy/laravel_points.json` and are used by the reproduction only. Without
them the MAE is off by 0.227 on every run, which is exactly that one player's 72 points.
Every realized-points score in the gate uses the official data.

## Step 2: every gate evaluation (all are disclosed)

| # | Variant | Params | v3 | Laravel 12 | Difference | Won/lost | Result |
|---|---|---|---|---|---|---|---|
| 14 | base (no fixture) | decay 0.85 | 23,869 | 26,337 | −2,468 (−9.37%) | 7/22 | missed |
| 15 | fixture | decay 0.85 | 26,215 | 26,337 | −122 (−0.46%) | 14/15 | missed |
| 16 | odds | decay 0.85 | 26,215 | 26,337 | −122 | 14/15 | missed (odds never applied: a bug) |
| 17 | odds, fixed | decay 0.85 | 25,977 | 26,337 | −360 (−1.37%) | 14/15 | missed |
| 18 | fixture | decay 0.75 | 26,349 | 26,337 | +12 (+0.05%) | 14/15 | passed |
| **20** | **fixture, after the backfill** | **decay 0.75** | **27,574** | **26,417** | **+1,157 (+4.38%)** | **20/9** | **passed** |

- The three variants were fixed before the first evaluation. `base` shows the fixture
  adjustment is worth about 9%.
- Bug found by run 16: odds name teams ("PSV Eindhoven", "Draw"), not home/away, so the
  odds variant was identical to fixture. Fixed in the as-of layer. 2025-26 has odds for
  rounds 32–34 only, so `odds` touches 3 folds; nothing can be learnt from them yet.
- **Between runs 15 and 18 nothing was tuned on the gate.** After run 15 the owner's rule
  was "keep iterating". To avoid fitting the 29-fold sum, a 27-point grid (usage decay
  0.75/0.85/0.92 × rate prior 4/8/16 × rating ridge 2/4/8) was scored on a separate
  development metric: the mean actual points of the 60 highest-xp players per round
  (about 1,700 player-rounds, far less noisy than 29 squads). Its best point (decay 0.75,
  prior 8, ridge 4: 53.72 against Laravel's 52.75 and v1's first 52.94) became v1's
  default, and the gate ran once more. Faster decay helps; Laravel also weights recent
  form (0.7 on the last five matches).
- Stopping at the first pass is itself a choice; with an interval this wide, a rerun on
  other folds could land either side.
- Run 20 changed data, not the model (same parameters as 18). The Scorito backfill
  (`topscout backfill`, 2026-09-23) replaced the legacy 2025-26 listings with Scorito's
  own contracts (club and position per contract, where the legacy import had the season
  registration and today's position), which moved Laravel's own score to 26,417, and
  added 2024-25 as a prior season. The baseline is re-scored on the current data at
  every gate run.

## Where the points go

Player-round accuracy on the same 29 folds, Laravel run 12 against v3 run 15:

| | Laravel | v3 |
|---|---|---|
| Spearman, top 150 by xp, per round | 0.176 | 0.186 |
| MAE, top 150 by xp | 36.2 | 35.2 |
| Pearson, all player-rounds | 0.467 | 0.475 |
| Mean actual of the top 11 by xp | 65.8 | 67.0 |
| Mean actual of the single highest xp | **87.9** | **72.1** |

v3 is as accurate or better everywhere except the one player at the top, the captain.
Both models captain the same five stars (Ueda, Saibari, Til, Veerman, Steijn); which one
hauls in a given round is close to a coin flip, and the captain counts double or triple.
Several fold captains, of both models, did not play at all: exactly what the live
availability and lineup inputs are for, and what no 2025-26 fold can show.

Laravel's own D46 metric (per-player season totals) is slightly worse for v3 run 18:
MAE ratio 0.223 against 0.213, Spearman 0.632 against 0.640. It rewards getting season
totals right, not weekly picks, and it did not decide.

## What the gate cannot see

- **Availability and lineups.** 2025-26 has neither, and Laravel ran with
  `neutral_missing_history`. v1's rules for them (out until the expected return, doubtful
  scaled by the source's probability, a confirmed lineup settles who starts, a predicted
  one moves p_start halfway) are unit-tested but unvalidated. From round 8 each live run
  can be scored on realized points with and without them.
- **Availability history.** Scorito no longer serves `playeravailability` for past
  rounds (404, checked 2026-09-23), so the backfill could not add it.
- **Unscored appearances.** Scorito awarded no points to some players who did play (27
  in 2025-26, 195 in 2024-25, of whom 91 were not on the market). They count 0, as they
  did for any manager who fielded them.
- **Odds** in 3 folds only.

## The model in one paragraph

xp per player per fixture = p_start × points per start + p_sub × points per sub
appearance. Usage comes from his club's recent matches during his current spell
(recency-weighted, absences count, shrunk to a price prior per position). Points are split
into Scorito's components (attack, clean sheet, conceded, result, the rest), each shrunk
to a price prior. The fixture scales each component against his club's average match
through a ridge-regularized Poisson fit on results before the cutoff. Code:
`topscout/src/topscout/projections/model.py`.

## Reproduce

```bash
uv run topscout backtest reproduce
uv run topscout backtest gate --legacy-run 12 --variant fixture
```

A gate run takes about a minute; it stores a `backtest_run` per model (provenance
`topscout`), with each fold's picks, realized points and hindsight optimum in
`backtest_fold.metrics`, and a projection run per fold as of its deadline.
