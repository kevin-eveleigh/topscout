# TODOs

Open work and ideas, with the slice they belong to. Anything that changes the numbers the solver reads
goes through the identical-fold backtest gate (`topscout backtest gate`, `docs/backtest.md`)
against the current model before it ships.

## Projection model v2 (slice 6, next)

**Measured 2026-09-25 (`docs/backtest.md`):** the price estimate fading (fade 0.25) wins
both development metrics (start log loss −8%, top-60 +0.8) but v2 missed the gate
against v1 (−2.4%, inside the noise band, on about 1.4 swapped starters per fold); stale
prices, the sub chance and the spread lost or were a wash. v1 stays live. Left open:
the fade could be re-judged on live rounds (start log loss on who actually started, from
round 8) without another look at the 29 folds.

Model v1 passed the gate (+4.4% over Laravel run 12; a tie like for like). Ideas to work
out in slice 6, alongside the audit of the signal sources (design doc, Next Steps), each
to be measured on its own against v1:

- **Let the price estimate fade for the start chance.** Own matches are discounted ×0.75
  per match back, so their total weight tops out near 4 while the price estimate always
  weighs 2: it keeps at least a third of the say, even after 30 starts in a row. Try a
  decay closer to 1, or a price weight that shrinks with the number of matches played
  (the points estimate already fades this way: it counts as 8 appearances, undiscounted).
- **Prices go stale within a half-season.** Scorito sets them at the start of the half and
  they don't follow form or injuries, so a player who lost his place keeps a starter's
  price. Options: weigh the price estimate less as the half goes on, or use how often
  players at a price actually started *recently* instead of the raw price.
- **A sub chance that depends on something.** It is one average per position now (28% for
  forwards). Candidates: price, minutes in recent sub appearances, the club's substitution
  habits.
- **The spread of outcomes.** The "meestal tussen X en Y" range assumes each appearance's
  points vary as a normal distribution with a spread equal to their mean (CV 1.0), which
  reaches below zero; the web app floors it at 0. Fit the real distribution per position
  from the appearance history (skewed: many small scores, a few hauls), which also matters
  for captaincy under uncertainty.
- **Availability and lineup rules, validated.** The doubtful default (0.5), the 10-day
  horizon, the predicted-lineup nudge (halfway to 0.9 / 0.1) and the confirmed-bench sub
  chance (0.4) were set by hand: there was no history to fit them on. The live
  round-by-round scoring of pre-deadline runs (from round 8) builds that history; refit
  them once a few months of it exist.
- **Sources that disagree.** Done in part (owner, 2026-09-25): blessuresenschorsingen
  leads when both sources list a player, fcupdate fills, and a match played after a
  statement (or on or after its own expected return) voids it (`core/availability.py`).
  Before, the most recent statement won, which was really the order the sources were
  fetched in. Still open: weigh the sources by their track record once
  `topscout audit signals` has a few rounds of accuracy (from round 8).
- **Double rounds and postponements in the explanation.** The player detail explains the
  first fixture of a round; a player with two matches shows only the first in full.

## Ingest

- **A reparse stamps each payload at its last sighting.** `Context.observed_at` is the
  payload's `last_seen_at`, which is right live (a page flipping back to old content is
  news now) but, on a replay, dates a page that stood unchanged for days at the end of
  that stretch. Harmless for the injury sites today (a page lasts about one fetch;
  no flip-backs, checked 2026-09-25), but a reparse of long-lived payloads would hide
  statements that stood at a deadline from the audit and the as-of layer. Fix: replay at
  `fetched_at`, and re-apply a payload that came back at the end of the one it replaced.
- **Injury pages are stored on almost every fetch.** blessuresenschorsingen changes
  between most 30-minute fetches, about 160 kB compressed each: some 3 GB a year (25 GB
  free on 2026-09-25). Strip the volatile markup before hashing, or prune old payloads
  once their parse is settled.

