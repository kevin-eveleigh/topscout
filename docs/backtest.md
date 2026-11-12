# Projection gate: v3 against Laravel, and model v2 (slices 4 and 6)

Run against the dev database (a copy of production's imported history), 2026-09-23 to
2026-09-26. Reproduce everything with the commands at the end.

## Verdict

**Live since 2026-09-26: v1 plus fitted situation factors (idea 7 below), a tie with v1
on the gate (27,434 against 27,574) and far better start chances (start log loss −18%).
The owner took the tie as a pass; v1 runs beside it as a live shadow.**

**v1 (gate run 20, after the Scorito backfill of 2024-25 and 2025-26): model v1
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
  fold's round, scored on whether he started. 14,421 player-rounds.
- **Top-60 mean** (higher is better): the mean official points of the 60 highest-xp
  players per round, the metric v1 was tuned on.
- Reported, never deciding: the role log loss (started, came on, didn't play) and the
  calibration of p_start by band.

`uv run topscout backtest dev [--param name=value ...]` computes both for v1 and a
candidate on the 29 folds of run 12, in memory (nothing stored).

The code of the ideas that lost (1, 2, 3, 5 and 6) was removed after they were recorded;
check out commit `2a450b6` to rerun them with the parameter names given below.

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

### Idea 2: stale prices

Scorito sets prices at the start of each half and doesn't move them with form. Idea 1
already lets a player's own record outweigh his price as matches pile up, so what is
left is narrower: should the fade count only the matches since his current price was
set, restarting at the winter repricing (2025-26: 297 listings repriced on 2025-12-20)?

Pre-registered (2026-09-25, before any run): `fade_since_price=true` at fade 0.25 and
0.5, each against idea 1 at the same fade (`fade_since_price=false`) and against v1.

| | Start log loss | Top-60 mean | Role log loss |
|---|---|---|---|
| idea 1, fade 0.25 | 0.35748 | **55.04** | 0.6207 |
| idea 2, fade 0.25 | **0.35709** | 54.82 | 0.6165 |
| idea 1, fade 0.5 | 0.36064 | **54.83** | 0.6318 |
| idea 2, fade 0.5 | **0.35748** | 54.57 | 0.6237 |

**Lost.** Against idea 1 it trades a hair of start log loss for a lower top-60 mean at
both fades, so it doesn't win on both. (Idea 1 at 0.25 reproduced exactly after the
as-of layer learned `price_since`.)

### Idea 3: a sub chance that depends on something

v1 gives every player his own sub rate shrunk to one average per position (28% for
forwards), estimated apart from his start chance and then capped at 1 − p_start.

Pre-registered (2026-09-25, before any run), each on its own against v1:
`sub_model=price` (the sub prior fitted on price per position, like the start prior) and
`sub_model=bench` (p_sub = (1 − p_start) × his rate of coming on when he didn't start,
shrunk to the position's rate).

A sub-chance change cannot move the start log loss, and it moves the top-60 mean only
through the small share of xp a sub appearance carries. The metric that sees it is the
role log loss, which was fixed as "reported". Put to the owner with the results.

| | Start log loss | Top-60 mean | Role log loss |
|---|---|---|---|
| v1 (`position`) | 0.38862 | 54.24 | 0.6390 |
| `price` | 0.38862 | 54.26 | 0.6381 |
| `bench` | 0.38862 | 54.27 | 0.6377 |

**Lost (a wash).** Start log loss unchanged, as expected; the role log loss improves by
0.1–0.2% and the top-60 mean by 0.02–0.03 points. Too small to matter whichever metric
decides, so the metric question never had to be settled.

### Idea 4: the spread of outcomes

Display only: the engine and the captain pick read xp, never the spread. Measured how
often a player's points fell below, inside and above the "meestal tussen X en Y" range
(`range_coverage` in `backtest dev`; a true 10–90% range holds 80%, 10% either side):

| | Below | Inside | Above |
|---|---|---|---|
| everyone | 3.9% | 88.2% | 7.9% |
| likely starters (p_start ≥ 0.5) | 6.6% | 82.1% | 11.3% |

**Not pursued.** For the players a lineup is made of, the normal-with-CV-1 range is
already close to honest, with a slightly heavy upper tail (hauls). A skewed fit per
position would move both ends by a few points and change nothing the solver reads.

### Idea 5: a player back from injury (owner, 2026-09-26)

v1 counts every club match he missed as a match not started, whatever the reason, so a
regular back from four matches out drops to a start chance of about 0.48 and needs three
or four starts to recover. Scorito records unused subs (an appearance with 0 minutes,
about 4,100 a season), so a match with no appearance at all means he wasn't in the
matchday squad: mostly injury or suspension, sometimes frozen out.

Pre-registered (2026-09-26, before any run): `skip_squad_absences=true`. A club match he
wasn't in the squad for is skipped: it neither counts as not starting nor ages his older
matches (this season and the prior one). Judged like the others, on its own against v1:
start log loss and top-60 mean decide, then the gate against v1. Reported alongside: the
same metrics for players whose last two or more club matches were squad absences at the
deadline, all of them and those back in the squad that round.

| | Start log loss | Top-60 mean | Role log loss |
|---|---|---|---|
| v1 | **0.3886** | **54.24** | **0.6390** |
| `skip_squad_absences` | 0.4899 | 48.24 | 0.8485 |

**Lost, badly.** The premise was wrong: after missing the squad, players start far less
than even v1 expects. Everyone with two or more squad absences at the deadline (1,860
player-rounds): v1 predicts 0.19, 0.02 started; idea 5 predicts 0.42. Those of them back
in the squad that round (325): v1 0.23, idea 5 0.46, actual 0.13.

A diagnostic on the case the idea was for, regular starters (at least 60% of his squad
matches started before the absence):

| Missed | Back in the squad | n | v1 | Idea 5 | Started |
|---|---|---|---|---|---|
| 2–3 matches | no | 147 | 0.42 | 0.76 | 0.00 |
| 2–3 matches | yes | 70 | 0.42 | 0.77 | 0.33 |
| 4+ matches | no | 229 | 0.23 | 0.77 | 0.00 |
| 4+ matches | yes | 40 | 0.26 | 0.77 | 0.12 |

Most of them were still out at the next deadline, and a regular back in the squad
started his first match back only a third of the time (an eighth after four or more).
v1's dip is about right, if anything generous. What separates "still out" from "back" is
the live signal: an injury source listing him (availability to 0) or a lineup naming him.

### Idea 6: a player back in the squad (owner, 2026-09-26)

Idea 5's diagnostic, taken further: regular starters back in the squad after two or more
absences started their 1st match back 25% of the time (v1 0.36; 54% came on), their 2nd
54% (v1 0.35) and their 3rd 65% (v1 0.40), playing a little shorter when they started
(75–80 minutes against a normal 82). So v1 is about right, slightly high, for the first
match back and recovers too slowly after it.

Pre-registered (2026-09-26, before any run): `skip_absences_before_return=true`. Squad
absences older than his latest appearance in a matchday squad (an unused sub counts) are
skipped; absences since then, while he is still out, count as in v1. Judged like the
others, with the match-back table reported alongside.

| | Start log loss | Top-60 mean |
|---|---|---|
| v1 | 0.38862 | **54.24** |
| `skip_absences_before_return` | **0.38734** | 53.93 |

| Match back (regular starters) | n | Started | v1 | Idea 6 |
|---|---|---|---|---|
| 1st (back in the squad) | 110 | 0.25 | 0.36 | 0.39 |
| 2nd | 106 | 0.47 | 0.35 | 0.63 |
| 3rd | 88 | 0.60 | 0.40 | 0.61 |

(2nd and 3rd: from what was known at the deadline, whether or not he made the squad.)

**Lost** (start log loss a hair better, top-60 lower). It fixes the slow recovery after
the first match back, but overshoots the second, and skipping every absence older than
his latest squad appearance also lifts players with a one-off absence (a suspension,
left out once) who were never injured. Not tuned further on these folds.

### The combined v2 gate run (2026-09-25)

Only idea 1 (fade 0.25) won, so v2 = v1 + `usage_prior_fade=0.25`. Gate run 22 against
v1 re-scored the same day (run 24; unchanged at 27,574):

| | Gate total | vs Laravel 12 | D46 MAE ratio | D46 Spearman |
|---|---|---|---|---|
| v1 (run 24) | **27,574** | +1,157 | 0.235 | 0.634 |
| v2 (run 22) | 26,906 | +489 | **0.191** | **0.700** |

**v2 misses: −668 (−2.4%) against v1**, 12 folds won, 16 lost, 2 level; paired bootstrap
90% −1,671 to +368 (v2 ahead in 13% of resamples). v1 stays the live variant.

Where it goes: the two models' squads differ by about 1.4 starters per fold (41 slots
over the 29 folds). v2's own picks averaged 61.5 points, v1's 74.6: a 13-point gap
against a standard error of about 14 on 41 appearances. The captain was the same in most
of the large losses. So every player-level measure prefers v2 and the squads it builds
did slightly worse on a handful of swaps; weak evidence, but it is the gate's call.

### Idea 7: situation factors, fitted (owner, 2026-09-26)

Instead of another hand-made rule, let the data set the adjustments: a calibration layer
on v1's start and sub chances, one fitted factor per situation.

Pre-registered (2026-09-26, before any fit):

- **Fit** on 2024-25 rounds 6–34 only, each as of its deadline; **judged** on 2025-26
  (the gate's 29 folds) by the usual rule: both development metrics, then the gate.
- **Start chance:** logistic regression of "started" on v1's start chance (as log-odds,
  with its own slope) plus these situation terms, ridge 1.0 on the terms:
  current squad-absence streak (1, 2–3, 4+ matches); 2nd or 3rd match back after two or
  more absences; last match's role (started, came on, unused sub); position; price band
  (under 1M, 1–2M, 2–3M, 3M+); fewer than three matches this season.
- **Sub chance:** the same terms on "came on, given he didn't start", against v1's
  p_sub / (1 − p_start); the calibrated p_sub is (1 − calibrated p_start) × that.
- Applied before the live lineup and availability adjustments, which stay as they are.
- Caveat known in advance: 2024-25 has no prior season in the data, so v1 is a little
  weaker there than in 2025-26.

Fitted with `uv run topscout backtest calibrate` (16,448 player-rounds, 2024-25 rounds
6–34) into `topscout/projections/calibration/situations-2024-25.json`. Read as factors on
the odds of starting: started his last match ×7.8, came on ×3.1, unused sub ×0.9; out one
match ×1.3, two or three ×0.48, four or more ×0.08; 2nd match back ×1.18, 3rd ×1.48;
fewer than three matches ×1.35; position and price between ×0.87 and ×1.26; and v1's own
log-odds at slope 0.90.

| 2025-26, 29 folds | Start log loss | Top-60 mean | Role log loss |
|---|---|---|---|
| v1 | 0.3886 | 54.24 | 0.6390 |
| idea 7 | **0.3199** | **55.85** | **0.5615** |

| Band | v1 predicted / started | idea 7 predicted / started |
|---|---|---|
| 0–10% | 0.08 / 0.01 | 0.04 / 0.02 |
| 10–30% | 0.16 / 0.07 | 0.18 / 0.17 |
| 30–50% | 0.39 / 0.37 | 0.39 / 0.36 |
| 50–70% | 0.61 / 0.69 | 0.61 / 0.58 |
| 70–90% | 0.78 / 0.90 | 0.84 / 0.85 |
| 90–100% | 0.95 / 0.77 | 0.92 / 0.91 |

Returning regular starters: 2nd match back 0.40 (started 0.47, v1 0.35), 3rd 0.57
(started 0.60, v1 0.40). The 1st match back gets 0.07: right for everyone still in an
absence streak (0.02 of them start); the live lineup and injury signals lift the ones
who are back.

**Gate (run 26): 27,434, against v1's 27,574: −140 (−0.5%).** 15 folds won, 14 lost;
paired bootstrap 90% −1,213 to +917, ahead in 42% of resamples. A tie by any statistical
reading, but under the rule (≥ v1) a narrow miss: the owner's call.

**Shipped (owner, 2026-09-26):** the owner took the tie as a pass, since the start and sub
chances friends see are far better and the squads are level. Live runs apply the factors
(`projection_calibration`); v1 without them runs as the shadow (`projection_shadow`,
replacing the fade's), scored with `topscout backtest live` from round 8. Switching back
is one setting.

### The live shadow (owner, 2026-09-26)

In each deadline's final hour the worker builds a second run beside the live one, for the
round about to close, stored as a `backtest` run with `kind: shadow` so no advice, alert
or page reads it (`projection_shadow`: JSON overrides on the live parameters). It first
shadowed idea 1's fade; since idea 7 went live the same day, the shadow is v1
(`{"calibration": ""}`). `uv run topscout backtest live` scores the last live and shadow
run before each played round's deadline on start log loss and the top-60 mean.

A played match where a side has nobody with minutes yet is left out of the start and role
scores (`left_out`), as the model leaves it out (4fa17b6). At our last fetch, 2026-10-12
around 14:00 UTC (one to two days after kickoff), Scorito still had FEY–AZ, AJA–NEC and
TEL–ADO live at 90+ minutes with every player at 0 minutes, though their points were in.
We had no later look until 2026-10-16: Scorito had moved that API to
sports-football.scorito.com and blocked the old host for everyone. The first scoring read all their starters as unused: start log loss 0.446 live against 0.416 for
the shadow, which looked like a clear loss for the factors and wasn't.

| Round | Player-rounds (left out) | Start log loss live / shadow | Top-60 mean live / shadow | Role log loss live / shadow |
|---|---|---|---|---|
| 8, three matches waiting (2026-10-16 09:30) | 320 (166) | **0.253** / 0.265 | 56.70 / **58.97** | 0.525 / **0.522** |
| 8, complete (2026-10-16 12:00) | 486 (0) | **0.288** / 0.301 | 56.70 / **58.97** | 0.579 / **0.566** |

Round 8 is split: the factors know better who starts (−4.5% start log loss), while v1's
top 60 scored 2.3 points more each. One round is noise for the top-60 mean (one player's
haul moves it by a point), so the factors stay live (the owner's principle: a better start
chance is worth showing). With the three matches in (the agent fetches them from Scorito's
renamed host, sports-football.scorito.com, since 2026-10-16) the split holds; judge over
several rounds before switching anything.

Rounds 9-12, scored 2026-11-12 (every played match with its minutes in, nothing left out):

| Round | Live run / shadow run | Start log loss live / shadow | Top-60 mean live / shadow | Role log loss live / shadow |
|---|---|---|---|---|
| 8 | 509 / 510 | **0.288** / 0.301 | 56.70 / **58.97** | 0.579 / **0.566** |
| 9 | 595 / 596 | **0.333** / 0.342 | 30.23 / **31.33** | **0.580** / 0.611 |
| 10 | 671 / 672 | **0.293** / 0.296 | 51.23 / **54.27** | **0.588** / 0.590 |
| 11 | 756 / 757 | **0.259** / 0.274 | 64.80 / **68.73** | **0.530** / 0.548 |
| 12 | 832 / 833 | **0.253** / 0.284 | 50.93 / **55.97** | **0.591** / 0.625 |

The split held in every round: the factors win start log loss 5 of 5 (about 6% lower) and
role log loss 4 of 5; v1 wins the top-60 mean 5 of 5 (about 3 points a player a round,
6%). Five of five is a pattern, not noise: the factors rank xp slightly worse. Two checks
on what the advice would have done, same runs (scripts run read-only on prod):

- The gate's measure, a round draft from the whole market scored on official points:
  live 5,058, v1 5,165 (−2.1%). Same XI and captain in 4 of 5 rounds; the gap is bench
  order plus round 10, where v1 started Trenskow (174).
- Lineup advice on the users' own squads (`best_lineup` on each team's 18 at the
  deadline, 11 team-rounds): live 9,164, v1 9,176, a tie.

**Owner, 2026-11-12: the factors stay live** (the 2026-09-26 principle: a better start
chance is worth showing when the advice on real squads doesn't lose). The cost shows where
the model picks from the whole market, so before the winter draft (slice 8) score the
phase draft both ways, and try refitting the factors on more seasons first.

### Ideas 8 and 9: expected goals from FotMob (owner, 2026-10-10)

The Laravel model used FootyStats xG and dropped it at the season switch: season totals
of a new season mean little, and FootyStats published none for weeks. FootyStats only
ever gives season totals as of today (one end-of-season 2025-26 snapshot survives in the
import), which no fold can use without leaking. FotMob publishes **per match** what Opta
measures: each team's xG, and each player's xG, xA and minutes, for 2024-25, 2025-26 and
2026-27 (24 of 24 sampled matches, 2026-10-10). Per-match numbers sit beside goals in the
same time-weighted fits, so the season switch gets the same treatment goals already get
(the prior season counts 0.5, ratings halve every 120 days); nothing is tuned for it.

Pre-registered (2026-10-10, before any FotMob data was stored or any fit was run):

- **Data.** FotMob's league pages give its match ids; each match's details give team xG
  and player xG, xA and minutes, stored per fixture and per player-fixture (provenance
  `fotmob`). A FotMob match is our fixture with the same two clubs within four days;
  a FotMob player is ours by name among his club's players that day. **Before any idea
  runs**, coverage is measured and reported: the share of fixtures with team xG, and of
  appearances with minutes that got a player row. Matching is fixed first if under 95%.
- **Leakage.** A match's xG exists from the final whistle; a fold reads only matches
  played before its deadline, like goals. The payloads are fetched now, after the folds,
  with the same standing as the Scorito backfill of results. FotMob may revise a
  match's xG later (Opta model updates): a small, disclosed risk.
- **Idea 8, club strengths from xG.** The ratings fit (`model.fit_ratings`) reads, per
  side of a match, (1 − w) × goals + w × xG instead of goals; goals alone where a match
  has no xG. One number w, everywhere the ratings are used: the fixture multipliers of
  every projection, and the match of the week when no odds exist.
  - **Fit** w on 2024-25 rounds 6–34: ratings as of each round's deadline, the log
    likelihood of that round's actual scores (independent Poisson, as the fit assumes);
    the best of w = 0, 0.1, ..., 1.0.
  - **Low-noise check** (deciding): out of sample, on every played match of 2025-26
    and 2026-27 so far, as of its round's deadline, the log likelihood of the actual
    scores is higher than with w = 0.
  - Reported, not deciding: match-of-the-week points on those matches, as for
    Dixon–Coles.
- **Idea 9, attack points from xG and xA.** In a player's points per start and per sub
  appearance (step 3 of the model), each appearance's attack points (Scorito types 2, 3,
  4 and 14) count as (1 − v) × the actual points + v × the expected points, where the
  expected points are c_goal × xG + c_assist × xA, c fitted per position by least squares
  through the origin on the appearances before the cutoff (as the price priors are).
  Appearances without FotMob numbers keep their actual points.
  - **Fit** v on 2024-25 rounds 6–34: as of each deadline, the squared error between a
    player's projected attack points per appearance of his role (started or came on)
    and the attack points he scored, over every player who played; the best of v = 0,
    0.25, 0.5, 0.75, 1.
  - Reported, not deciding: the same squared error on 2025-26.
- **Judged** on the gate's 29 folds against **today's live model** (v1 + idea 7, not
  bare v1), the usual rule: the top-60 mean is higher; the start log loss is no worse
  (neither idea touches the start chance, so it should not move); and idea 8 also needs
  its low-noise check. The winners are then gated **once, together**, against live
  re-run on today's data: they pass at a total ≥ live's. If w or v comes out at 0, that
  idea has lost before it is judged.
- Losers are recorded here, as for ideas 1–6.

**Result (2026-10-10): both ideas lose on the top-60 mean.** Each predicts its own target
better out of sample; neither picks better players, so neither reaches the gate.

Coverage (`topscout backtest xg-coverage`, after `topscout fetch fotmob` on the dev
database): FotMob has team xG for every played fixture, 306 of 306 in 2024-25 and
2025-26 and 63 of 63 in 2026-27 (round 8 had not been ingested locally), and every
Scorito appearance with minutes in those fixtures got a FotMob player row: 9,353, 9,369
and 1,799, no misses. As a check on the matching, the two sources' minutes correlate at
1.000 (2 of 20,521 differ by more than 10) and no Scorito goal lacks FotMob xG.

**Fits on 2024-25 rounds 6–34** (`backtest xg-ratings` and `xg-attack`, live parameters):

| w (idea 8) | 0 | 0.2 | 0.4 | 0.6 | **0.8** | 1.0 |
|---|---|---|---|---|---|---|
| Log likelihood, 261 matches | −798.78 | −793.17 | −789.10 | −786.61 | **−785.78** | −786.68 |

| v (idea 9) | 0 | 0.25 | **0.5** | 0.75 | 1 |
|---|---|---|---|---|---|
| Attack points MSE, 7,886 appearances | 889.77 | 882.97 | **880.06** | 881.06 | 885.95 |

**Idea 8's low-noise check passes.** Out of sample, as of each round's deadline:

| | w = 0 | w = 0.8 |
|---|---|---|
| Log likelihood, 2025-26 (306 matches) | −931.76 | **−926.06** |
| Log likelihood, 2026-27 so far (63) | −207.07 | **−205.19** |
| Pick points, all 369 (reported) | 14,336 (35 exact) | 15,552 (42 exact) |

(The w = 0 pick total is the Dixon–Coles section's 14,336: the harness reproduces the
live pick. 2025-26 gains 1,344 points, 2026-27 so far loses 128.)

Idea 9's reported error on 2025-26: MSE 940.77 at v = 0, 925.73 at v = 0.5.

**The deciding metrics, the gate's 29 folds, against today's live model:**

| | Start log loss | Top-60 mean | Role log loss |
|---|---|---|---|
| Live (v1 + idea 7) | 0.31991 | **55.849** | 0.56152 |
| Idea 8, w = 0.8 | 0.31991 | 55.277 | 0.56152 |
| Idea 9, v = 0.5 | 0.31991 | 55.744 | 0.56152 |

The start log loss doesn't move, as expected. The top-60 mean drops by 0.57 (−1.0%)
for idea 8 and 0.10 (−0.2%) for idea 9: both lose, and neither was gated. Club
strengths and attack rates read from chances fit the scores better, but the 60
highest-xp players a round score no more; why was not investigated (that would be
tuning on the deciding metric).

Not decided by this rule, and the owner's call: the match-of-the-week pick on its own.
Judged as Dixon–Coles was (better likelihood, at least as many points), w = 0.8 would
pass for the pick when no odds exist, with a far larger margin than Dixon–Coles had. That
reading came after the data was seen, so it would be a new decision, not a pass.

**Shipped for the pick only (owner, 2026-10-10).** Live runs store the pick's goal rates
from club strengths fitted with w = 0.8 (`model.PICK_XG_WEIGHT`) where no odds exist;
the projections keep w = 0. Each stored pick records its `xg_weight`, as it does ρ. To
watch: 2026-27 so far is the one test stretch where w = 0.8 scored fewer pick points
(−128 on 63 matches).

## The match-of-the-week score: Dixon–Coles (owner, 2026-10-09)

**Pre-registered before any run.** The pick (`engine/prediction.py`) treats home and
away goals as independent Poisson counts, which is known to put too much weight on 1-0
and 0-1 and too little on 0-0 and 1-1. The idea: the Dixon–Coles correction, one extra
number ρ that only reweights those four low scores. It came up on round 8's FEY–AZ,
where Poisson picks 1-0 by 0.3 expected points over 2-1.

- **Goal rates** exactly as the live pick gets them (`model.fixture_rates`): bookmaker
  odds fetched before the round's deadline where there are any, else the club-strength
  fit, built as of each round's deadline.
- **ρ is fitted on 2024-25 only** (maximum likelihood of the actual scores, a grid from
  −0.30 to 0.20 in steps of 0.01) and **tested on 2025-26 and 2026-27 so far**, out of
  sample.
- **Measured on every played match of the test seasons** as if each were the match of
  the week (about 370 instead of about 40), and on the real matches of the week apart:
  Scorito points of the pick (64 for the outcome, 128 for the exact score), plus the log
  likelihood of the actual score (the low-noise metric).
- **Rule:** Dixon–Coles replaces the Poisson pick when, on the test seasons, it has a
  better log likelihood **and** scores at least as many points over all played matches
  (a tie passes). Otherwise the pick stays as it is. The result is recorded here either
  way.

**Result (2026-10-09): it passes the rule, by a hair.** ρ fitted on 2024-25 (306
matches) is **−0.03**, close to zero: the Eredivisie data shows little of the low-score
effect (other leagues often fit around −0.1). On the 369 test matches:

| | Poisson | Dixon–Coles (ρ −0.03) |
|---|---|---|
| Points, all played matches | 14,272 | **14,336** (+64; 90% interval 0 to +192) |
| Exact scores hit | 34 | 35 |
| Log likelihood | −1,137.92 | **−1,137.66** |
| Picks that differ | | 20 of 369 |
| Points, the 41 real matches of the week | 1,472 | 1,472 |
| Points, the 74 matches with odds | 3,008 | 3,008 |

The whole gain is one extra exact score; the likelihood gain (0.26) is within noise for
one extra parameter. Round 8's FEY–AZ stays **1-0** with ρ −0.03 (P 9.65% against 2-1's
9.59%); only a ρ near −0.13 would flip it to 2-1, and the data doesn't support that.

**Shipped (owner, 2026-10-09)**, as the rule says, knowing the effect is small:
`DIXON_COLES_RHO = -0.03` in `engine/prediction.py`; each stored pick records its ρ.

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
