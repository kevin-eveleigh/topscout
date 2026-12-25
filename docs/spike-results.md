# Slice-1 spike results: the exact-solver bet

Date: 2026-09-22. Data: projection run 365 (2026-27, first-half lock horizon, rounds 5–17). Machine: Apple M1, one thread, HiGHS 1.15.1, Python 3.13. Raw numbers: `docs/spike-measurements.json` (`uv run python scripts/spike_measure.py` reproduces them).

## Verdict

**The bet holds.**
- Every model solves to *proven* optimality on the real 13-round horizon.
- The worst cold phase draft takes 8.3 s, against a 30 s target.
- Exact solving beats the old optimizer by 0.8% under one objective, and shows its cheap cost estimators were off by 1.6–9×.
- The LP relaxation turns out to be a near-exact, 0.08 s ranking tool for draft questions.

**What doesn't fully hold, and what to do:**
1. **Re-solves.** One of 18 exact decision re-solves took 20.4 s, against a 10 s target. Handle it with a per-question time limit and a bound range, which D16 already provides.
2. **First screen.** It takes 52.8 s on an M1, against a 60 s target, with no headroom for a slower cloud vCPU. Stream it instead: show the LP-bracketed ranking at about 12 s and let the exact costs fill in.
3. **Memory.** A phase solve peaks at about 0.5 GB, and a whole draft session process at 0.8 GB. The smallest VPS is too small; size for 4 GB.
4. **Realized points.** After 3 of 13 rounds there is no signal either way, as expected (see below).

## Timings and memory vs targets

| Model (real data) | Build | Solve | Peak RSS | Target | |
|---|---|---|---|---|---|
| Lineup (fixed 18, one round) | – | 4 ms median, 22 ms max | 45 MB | – | ✓ |
| Round draft (round 5 / super-captain round 11) | 0.02 s | 0.05 s / 0.41 s | 69 MB | – | ✓ |
| Phase draft, cold, 08-31 snapshot (17,200 cols, 11,295 rows) | 0.02 s | **8.3 s** (3 runs: 8.30 / 8.37 / 8.32) | ~530 MB | < 30 s | ✓ |
| Phase draft, cold, 09-04 snapshot | 0.02 s | 1.2 s | 126 MB | < 30 s | ✓ |
| Decision re-solve, reused model with patch start (18 exclusions) | – | median 1.3 s, p90 7.4 s, **max 20.4 s** | 803 MB (whole session) | < 10 s | 17/18 |
| Same, no MIP start | – | median 1.6 s, max 18.4 s | | | |
| LP bound + replacement patch per question | – | 0.08 s + 0.08 s | | | ✓ |
| First draft screen (baseline + 18 brackets + exact top 6) | | **52.8 s** | | < 60 s | ✓ (tight) |
| Alternatives, 20 at distance ≥ 3 | | 8–26 s *each*; 208–355 s total | ~750 MB | – | background only |
| Transfer (13 or 10 rounds, t_max = 2) | | 0.6–0.9 s | – | – | ✓ |

Notes:
- **Every phase solve closes at the root node** (1 node). The time goes into root cuts and heuristics, not branching.
- **The warm start** (the replacement patch as a MIP start) only matters when the patch is already near-optimal. For four low-cost questions (Seedorf, Demircan, Reiziger, Tadic) it cut 9–11 s to 1.3–2.7 s; elsewhere it made no difference. Reusing the model saves only build time (0.02 s).
- **Memory is instance-dependent.** The 08-31 instance peaks at 530 MB against a 47 MB model. Symmetry detection isn't the cause (turning it off saves 50 MB); capping the cut and conflict pool (`mip_pool_soft_limit=1000`) lowers it to 422 MB at the same speed. The 09-04 instance needs 126 MB.

## Old optimizer vs v3, under one objective

Every comparison re-scores the old optimizer's squads under the v3 objective (exact lineups, EV captain, ×3 in rounds 11 and 17) on the 08-31 snapshot the old run saw. The MILP must beat all of them; that part is only a sanity check, because an old squad is a feasible point.

| | Old best (its own objective) | Old best, re-scored | v3 exact | v3 gain |
|---|---|---|---|---|
| Sample run 1 (Base, no locks, 47 squads) | 14042.17 | 14113.36 (squad #19) | **14226.41** | **+0.80%** (+113 pts) |
| Sample run 2 (4 locks, 2 excludes) | 13958.86 | 14030.06 | 14098.69 | +0.49% |
| Sample run 3 (5 locks, 2 excludes) | 13963.49 | 14034.68 | 14098.69 | +0.46% |

- v3's squad shares 13 of 18 players with the old best. The difference is Ueda plus Tadic, Koopmeiners and two fillers, instead of Hadj Moussa, Valente, Rots, Bednarek and Schouten. EV captaining makes a second 6M forward pay.
- The old sample spans 6.05% under the v3 objective, and 36 of its 47 squads sit within 2.5% of the old best.
- At the real lock (09-04), with Ueda gone, v3's optimum is 14202.69. Losing Ueda costs only 23.7 pts.

## Does the 2.5% plateau survive an exact solve?

**Yes, at about half the width.** The measurement depends heavily on how "different" is defined:

| Alternatives (20, each ≥ 3 players different from every earlier one) | Spread best → 20th | #2 | Players in all 20 | Distinct players |
|---|---|---|---|---|
| Cut on all 18 players | 0.06% (14226 → 14218) | −0.005% | 12 | 45 |
| Cut on the scoring core (players starting in ≥ 7 of 13 rounds) | **1.23%** (14226 → 14051) | −0.26% | 3 (Til, Pepi, el Arguioui) | 43 |

- **The 18-player cut is useless.** It is satisfied by swapping bench and tribune fillers, which is the old "tribune twins" problem, so it reports a fake 0.06% plateau.
- **The core cut measures real alternatives:** squads that start different players cost 0.26% (#2) to 1.23% (#20).
- **The old 2.5% band mixed real flatness with search error.** Its best was 0.8% below the optimum, and its samples scattered 6%.

## Decision costs: Pepi and the whole squad

Pepi's exclusion cost on the 08-31 snapshot, every estimator under the v3 objective:

| Estimator | Cost | % of optimum |
|---|---|---|
| **Exact (one restricted solve)** | **308.16 pts** | **2.17%** |
| LP relaxation (lower bound) | 297.05 | 2.09% |
| Replacement patch (upper bound) | 510.70 | 3.59% |
| Old in-sample (best old squad vs best of the 3 old squads without him) | 767.84 | 5.44% |
| Old constrained search, captain-blend objective (memory) | – | 2.08% (different objective: context only) |

Exact exclusion cost of every player in the optimal squad:

| Player | Price | Exact | LP bound | Patch | Re-solve |
|---|---|---|---|---|---|
| Ricardo Pepi | 6.0M | 308.2 (2.17%) | 297.1 | 510.7 | 1.3 s |
| Guus Til | 5.5M | 107.1 (0.75%) | 86.6 | 340.7 | 8.5 s |
| Jari De Busser | 2.5M | 101.1 (0.71%) | 74.7 | 238.5 | 7.4 s |
| Søren Tengstedt | 2.0M | 80.1 (0.56%) | 71.6 | 134.4 | 2.4 s |
| Ryan Flamingo | 3.5M | 74.8 (0.53%) | 70.5 | 121.2 | 1.2 s |
| Mauro Júnior | 4.5M | 66.4 (0.47%) | 37.1 | 180.6 | **20.4 s** |
| Gjivai Zechiël | 3.5M | 30.1 (0.21%) | 30.1 | 100.2 | 0.6 s |
| Mateo Chávez | 2.5M | 29.1 (0.20%) | 19.0 | 99.8 | 1.5 s |
| Ayase Ueda | 6.0M | 23.7 (0.17%) | 12.6 | 208.1 | 1.1 s |
| Wouter Goes | 2.0M | 15.3 (0.11%) | 15.3 | 45.7 | 0.6 s |
| Rafik el Arguioui | 1.0M | 14.2 (0.10%) | 14.2 | 77.0 | 0.6 s |
| 7 others | 0.5–3.5M | 0–9.2 (≤ 0.07%) | ≤ 0 | 0–128 | 0.8–2.6 s |

- **The LP bound ranks the top 6 exactly right, in the same order.** It is within 30 pts (0.21% of the optimum) of every exact cost, and within 0.01 pts for three players (Zechiël, Goes, el Arguioui).
- **The patch overstates everything:** 1.6× for Pepi and 8.8× for Ueda. It is useful as a MIP start and an upper bound, not as a ranking.
- **Against the old wizard's first screen** (memory; captain-blend objective and noisy, so indicative only), the exact costs reorder the questions:

  | Player | Old wizard | Exact |
  |---|---|---|
  | Goes | 1.07% | 0.11% |
  | Tengstedt | 1.98% | 0.56% |
  | De Busser | 0.37% | 0.71% |
  | Zechiël | 0.00% | 0.21% |
  | Flamingo | 0.31% | 0.53% |
  | Pepi | 2.49% | 2.17% |

## Transfers

- **Ueda case.** The 08-31 optimum still holds Ueda when the lock arrives; he left the market on 09-01. The model sells him for Anis Hadj Moussa (FWD, 4.0M) in round 5 for **+152 pts net**, after the forfeited 250. The solve takes 0.9 s.
- **Lock squad, rounds 8–17.** Nothing has changed since the lock (same projection run), and the model correctly advises no swap. The solve takes 0.6 s.
- Players who left the market are modelled as unbuyable with xp 0, so a roster holding one still solves and gets "sell" advice.

## Realized points: running check, rounds 5–7 of 13 (PARTIAL)

Lineups are picked on projections, then scored on official Scorito points.

| Squad | R5 | R6 | R7 | Total |
|---|---|---|---|---|
| v3 at the lock (09-04 snapshot) | 947 | 822 | 1133 | **2902** |
| Old best, squad #19 (08-31) | 1009 | 838 | 1108 | **2955** |
| Old top 10 by re-scored xp, mean (range) | | | | 2660 (2434–2955) |
| v3 at 08-31, still holding Ueda | 950 | 510 | 798 | 2258 (not a fair reading: Ueda would have been sold before the lock) |

- **v3 trails the old best by 53 pts (1.8%) so far.** The two squads differ in 4 players, so the SD of their realized gap over 3 rounds is about 220 pts. The gap is about 0.2 SD, which is no signal.
- **The old best also happens to be the luckiest of the old top 10.**
- The next readings come automatically as rounds are played: re-run `scripts/export_run365.py`, then `spike_measure.py one realized`. The full 13-round reading lands after round 17 (results around 2026-12-21).

## VPS sizing

- **Memory.** A draft-session process peaks at about 0.8 GB, and a single phase solve at up to 0.53 GB. With D6's solve concurrency of 2, plus Postgres, the API and the alerts worker, **4 GB RAM** is the floor. 2 GB would swap or OOM on draft night.
- **CPU.** Solves are single-threaded, so the box needs 2 concurrent solves plus the API and alerts: **3–4 vCPU**. Single-thread speed matters more than core count.
- **The M1 caveat.** An Apple M1 core is faster than a typical shared cloud vCPU, so expect the 52.8 s first screen to exceed 60 s on the VPS unless it is streamed (proposal 3). Phase solves (8.3 s) stay well inside 30 s.
- **Recommendation:** a 3–4 vCPU / 4–8 GB instance, which should still fit the design's €5–10/month (check current pricing). Run `scripts/spike_measure.py` on the chosen box in slice 2, before relying on the December load test (T12).

## T2: game rules and bookmarklet (answered 2026-09-22)

The checklist and the read-only probe are in `docs/t2-checklist.md` and `tools/scorito-probe.*`. The owner ran probe v1 on their own team page (`/footballmanager/312/8`) and on a poule member's ranking page, in Chrome on macOS. The answers are in ruleset **version 2**.

| Question | Answer | Effect |
|---|---|---|
| Bench auto-subs | **None.** Players place starters, bench and tribune by hand every round. | `auto_subs: false` confirmed; the lineup model stands as is. |
| Match of the week | **128 in total** for an exact score, 64 for the right outcome only. | `exact_includes_toto: true`. The pick maximizes 64·(P(outcome) + P(score)), so B = 64. |
| Trial rounds scrapped | Varies per half (0–3). 2 in the first half of 2026-27; the rules page announces none for the winter. Not worth modelling, because you always field the best team. | Second half `free_rounds_dropped_worst: 0`; proposal 9 is withdrawn. |
| Second-half lock | Info page: team definitive **13-02-2027**. Owner's reading: **round 23** (free rounds 18–22). | Provisional in the ruleset. If Scorito moves round 22's deadline to Saturday 13 February, amend to round 22. **Amended to round 22 on 2026-12-25 (ruleset v4).** |
| Golden subs | +250 per unused sub, max 2 per half, no separate cost. | Settled earlier. |
| Budget | The live `gamePhase` still says 50M for the second half. | Provisional until the window opened on 2026-12-18; then Scorito said 45M (ruleset v3, 2026-12-19). The numbers in this file were computed with v2 (50M); the golden fixtures stay pinned to it. |

**Scorito disagrees with itself on the lock date.** The live `gamePhase` API (probe, 2026-09-22) still says team selection closes 2027-02-05, while the info page says 13-02-2027. This confirms D8: ingest must parity-check and alert the owner, never overwrite the ruleset from the API.

### Bookmarklet findings (probe v1)

- **A cross-origin POST works today, and Scorito is told about it.** `fetch` to httpbin.org returned 200. Each POST also fired a `connect-src` violation with disposition `report`: two events per POST, so apparently the preflight and the request. So the staged report-only policy already names our target domain to `cspviolations.scorito.com` on every sync, and would block the POST outright the day Scorito enforces it. This supports proposal 8.
- **The lineup API exposes everything the sync needs.** `weekselection/{marketRoundId}` returns:
  - `players`: 18 entries of `{teamPlayerEnrichedId, type}`, where `type` is the role;
  - `formation` (for example "3-3-4" with per-line counts);
  - `captainTeamPlayerEnrichedId`, `marketRoundId` and `datePredicted`.

  `teamselection/{gamePhaseId}/{round}` returns the 18 squad ids. The `type` → starter/bench/tribune mapping is still unconfirmed. Probe v2 reports the counts per `type`, and since the roles are 11/4/3, those counts identify the mapping. A parser can also derive it from the counts and validate it against `formation`.
- **More endpoints the sync can use:**
  - `matchofweekprediction/{n}`: the user's own match-of-the-week prediction;
  - `teamselectionsubstitute/{n}`: probably golden-sub usage;
  - `marketplayerpoints/{n}`: points per player.
- **Rival data (owner).** A member sees another member's **previous** round only: points and that round's lineup. The current round's lineup and captain stay hidden until the deadline.
  - In the **locked stretch** the squad is fixed, so the rival's squad is effectively visible before every deadline from the second locked round on. Only a golden sub made this round is unknown.
  - In the **trial and free rounds**, rivals' teams are hidden.
  - Scorito serves this through `opponentprediction/{n}/{n}`, which the ranking page loads.
- **Mobile (owner).** The owner plays TopCoach in a laptop browser and uses the Scorito app on the phone. The app can't run a bookmarklet, so an app-only friend can't sync that way.
- **No `<meta>` CSP.** The header policy is the whole policy.

Nothing in T2 remains open. Probe v2 would only confirm which `type` code is starter, bench or tribune, and a parser can derive that from the 11/4/3 counts and check it against `formation`.

## Decision tree prototype (2026-09-23)

`engine.tree.DecisionTree`, measured by `scripts/tree_measure.py` on the **09-04 lock market** (Apple M1, one thread). Raw numbers: `docs/tree-measurements-0904.json`.

**Build, as a nightly batch would run it:**

| Depth | Decision sets | Solved | Free hits | Distinct squads | Wall time | Solve time median / p90 / max |
|---|---|---|---|---|---|---|
| 0 (best squad) | 1 | 1 | – | 1 | 1.2 s | – |
| 1 (18 drops + 10 adds) | 28 | 28 | 0 | 24 | 74 s | 1.2 / 7.5 / 8.7 s |
| 2 | 453 | 360 | 93 (21%) | 312 | 909 s | 1.4 / 6.4 / 11.9 s |
| **Total** | **482** | **389** | **93** | | **16.4 min** | peak RSS 722 MB |

- **Every node is proven optimal**, none infeasible. Drop costs run from 0 to 4.84% at depth 2.
- **Depth 3 in full** would be about 12,700 decision sets, roughly 10,000 solves at ~2.5 s, so about 7 hours on one core. That's too much for every projection run, but a likeliest-first slice within a time budget is fine.
- **On a VPS**, expect depth 0–2 to take about 25–35 minutes on one slower core, or about half that with two workers.

**Replays against the cache:**
- **The real wizard session** (2026-08-31: exclude Flamingo and Goes, keep five) was answered entirely from cache: both steps were free hits, with zero live solves.
- **40 synthetic sessions**, 181 steps: each user picks from the squad they're shown, 70% drop a random player, 30% add one of the top 20 by xp.

  | Step depth | From cache | Live |
  |---|---|---|
  | 1 | 36 of 40 | 4 |
  | 2 | 24 of 40 | 16 |
  | 3 and deeper | 8 of 101 (free hits) | 93 |

  - **Every miss at depth 1–2 is an add outside the 10 precomputed candidates** (candidates 11–20), or follows one. That's certain by construction, since all drops of every depth-1 squad are built.
  - **Live solves** (113): median 1.5 s, p90 4.6 s, slowest 12.2 s. The slowest would hit the 10 s cap and show a bound range.

**What it means for the design:**
1. **Depth 0–2 is nightly-feasible and covers the realistic session.** Deeper steps can be live: they're fast, and each result is written back for everyone.
2. **Spend the batch on more "add" candidates rather than more depth.** Use 20–30 candidates ranked better than raw xp (value, form, what friends actually add). Each extra candidate costs about 1 + 28 solves.
3. **The subset rule is cheap and pulls its weight:** 21% of depth-2 nodes, and all of the real session.

## Proposed design-doc changes

Proposals 1–4 and 10 are **applied** to the design doc (2026-09-23), folded into the decision tree. The rest are not applied yet; they are for the owner to approve.

1. **Engine, "Cost of a decision"** (applied): at most one restricted solve per question. A decision that agrees with the node's squad costs exactly 0 with no solve.
2–4. ~~LP ranking, a streamed first screen, core-cut alternatives~~ **Replaced by the precomputed decision tree (owner, 2026-09-23; applied to the design doc, D11, T10, T12 and success criteria).**
   - The worker precomputes, per projection run, the best squad for every decision set a session is likely to reach. Nodes are keyed by decision set, and "free hits" reuse any cached squad that already satisfies a superset.
   - Children (drop one player or add one candidate) give both the exact decision costs and the alternatives: the best child of the root is the exact second-best squad (Lawler/Yen).
   - Sessions become lookups. Live misses are solved with a 10 s cap and written back. LP bound and patch are only an instant fallback bracket for a miss.
   - Prototype and measurements: see "Decision tree prototype" below.
5. **D9 determinism, as implemented and tested:**
   - Integer centi-point objectives, with `mip_abs_gap` 0.5 (below 1 unit) proving main optimality.
   - An exact-oracle cross-check on every solve, twin players canonicalized to the lower id, and inputs ordered by id.
   - Solver state cleared before every solve, so a reused model's answer never depends on earlier questions. This was tested with interleaved questions ×20.
   - The ε tie-break stays, as best effort.
6. **Slice 2 data model** (applied in slice 2 as `market_listing`, 2026-09-23):
   - `player_price` and market membership become validity intervals (effective from and to), and pools are built as of a timestamp. 26 players left the market between 08-31 and 09-04.
   - Players who left stay representable (xp 0, unbuyable), so a roster holding one still solves.
7. **Transfer model:** departures produce forced-sell advice. The Ueda case gains +152 net.
8. **Bookmarklet (confirmed by the probe):** open the TopScout PWA in a new tab with the payload in the URL fragment, and let the PWA post it using the user's session.
   - This removes any dependence on Scorito's `connect-src`: the staged report-only policy would block a direct POST.
   - It sends no CSP violation reports naming our domain to Scorito. Today every direct POST sends two.
   - It puts no import token in the bookmarklet, which simplifies D7.
   - The payload is the `weekselection` response (roles, formation, captain), the `teamselection` squad and the `matchofweekprediction`.
9. ~~Round mode upside variant for scrapped trial rounds~~ **Withdrawn** (owner: it varies 0–3, none is announced for the winter, and you always field the best team). The ruleset keeps the number as a record only.
10. **D12 VPS** (applied): "smallest box" becomes "3–4 vCPU / 4 GB minimum", with the December load test now covering the tree batch and live misses.
11. **Engine API:** expose the closed-form lineup oracle for scoring and backtests. It is exact, needs no solver, and is milliseconds per squad. The lineup MILP stays for future role locks.
12. **Parked with rival-aware (owner, 2026-09-23: rival knowledge only pays in the last 2–3 rounds).** When revived, rival-aware works from squads, not lineups. Before a deadline, rivals' current lineups and captains are hidden, while their locked squads are known.
    - So `share` in xp·(1 − λ·share) uses each rival's squad with a *predicted* lineup (their projection-optimal XI, or last round's), never an observed one.
    - Rival-aware only runs in the locked stretch, because rivals are hidden in the free rounds.
13. **Friends' squads from one member's league view (locked stretch).** Each member's fixed squad is visible to the league through last round's lineup. So one member's sync (the owner's, on a laptop) can import every member's squad before each deadline from the second locked round on.
    - **What it fixes:** app-only friends need no bookmarklet for most of the season.
    - **What each friend still syncs themselves:** only the free rounds and the first locked round. There, round mode recommends a full squad anyway, and "I used the recommendation" is a one-tap answer in Telegram or the PWA.
    - **Symmetry:** it only uses what the league can already see in Scorito, so the symmetry rule holds.
    - **Consent:** make it an explicit opt-in per friend ("use my league-visible squad"), and keep the paste-JSON fallback.

## Caveats

- **xp** is run 365's raw `round_xp`. Injured players are already near zero (45 players, 42 xp in total). Departures are handled through market membership. The old pool's availability scaling is not reproduced, so comparisons re-score the old squads rather than re-running the old optimizer.
- **Clubs** are current clubs; the source has no club history.
- **Machine.** Timings are from an Apple M1. Determinism was verified on macOS arm64 only; Linux CI will confirm it across platforms.
- **Realized points** cover 3 of 13 rounds and are reported as partial. They catch gross failure, not small edges.
