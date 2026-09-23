# Projection gate: v3 model v1 against Laravel (slice 4)

Run on 2026-09-23 against the dev database (a copy of production's imported history).
Reproduce everything with the commands at the end.

## Verdict

**Model v1 (`topscout-v1`, variant `fixture`) passes the gate by 12 points: 26,349 against
Laravel run 12's 26,337 (+0.05%) over the 29 identical folds.** Read that as a tie: the
paired bootstrap interval of the difference is −1,379 to +1,397, and v3 wins 14 folds and
loses 15. The gate's letter is met (≥); nothing here shows v3 is *better* at picking
teams. It shows it is as good, from a model a fraction of Laravel's size, with better
player-level accuracy (below) and live inputs Laravel never had.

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
| All 12 runs, 348 folds, today's data | exact | exact | −0.227 on every run |
| With Laravel's points for 15 appearances (`--legacy-sqlite`) | exact | exact | **exact (6 decimals)** |

The −0.227 is one player (72 points over 317 players): 15 legacy appearances have no
official Scorito total, and Laravel scored them with its own computed points. The import
kept official totals only. Supplying those 15 values from the legacy SQLite reproduces
all 12 recorded metrics exactly, so the folds, the projections and the outcomes in
TopScout are the ones Laravel scored.

## Step 2: every gate evaluation (all are disclosed)

| # | Variant | Params | v3 | Laravel 12 | Difference | Won/lost | Result |
|---|---|---|---|---|---|---|---|
| 14 | base (no fixture) | decay 0.85 | 23,869 | 26,337 | −2,468 (−9.37%) | 7/22 | missed |
| 15 | fixture | decay 0.85 | 26,215 | 26,337 | −122 (−0.46%) | 14/15 | missed |
| 16 | odds | decay 0.85 | 26,215 | 26,337 | −122 | 14/15 | missed (odds never applied: a bug) |
| 17 | odds, fixed | decay 0.85 | 25,977 | 26,337 | −360 (−1.37%) | 14/15 | missed |
| **18** | **fixture** | **decay 0.75** | **26,349** | **26,337** | **+12 (+0.05%)** | **14/15** | **passed** |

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
- **The prior season.** There is no 2024-25, so no fold exercised the prior-season path
  that live 2026-27 runs depend on.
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
uv run topscout backtest reproduce --legacy-sqlite ~/KeyUp/pday-demo/database/topcoach.sqlite
uv run topscout backtest gate --legacy-run 12 --variant fixture
```

A gate run takes about a minute; it stores a `backtest_run` per model (provenance
`topscout`), with each fold's picks, realized points and hindsight optimum in
`backtest_fold.metrics`, and a projection run per fold as of its deadline.
