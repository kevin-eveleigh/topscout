# TODOs

Open work and ideas, with the slice they belong to. Anything that changes the numbers the solver reads
goes through the identical-fold backtest gate (`topscout backtest gate`, `docs/backtest.md`)
against the current model before it ships.

## Projections (slice 6 and after)

Model v2 was worked through on 2026-09-25/26 (`docs/backtest.md`: seven ideas, the
losers too). Live since 2026-09-26: v1 plus fitted situation factors (idea 7), with v1
as a live shadow. Left:

- **Score the shadow from round 8** (`topscout backtest live`) and switch back if the
  factors do worse on live rounds (`TOPSCOUT_PROJECTION_CALIBRATION=`).
- **Refit the situation factors on more seasons** (2024-25 and 2025-26), judged on
  2026-27's live rounds, never on the folds it was fitted on.
- **Availability and lineup rules, validated.** The doubtful default (0.5), the 10-day
  horizon, the predicted-lineup nudge (halfway to 0.9 / 0.1) and the confirmed-bench sub
  chance (0.4) were set by hand: no injury or lineup history exists anywhere
  (sportsgambler keeps no archive). Refit them on the rounds captured live, from round 8,
  with `topscout audit signals`; say so plainly while there are too few.
- **Weigh the injury sources by their track record** once the audit has a few rounds of
  accuracy. For now blessuresenschorsingen leads and fcupdate fills
  (`core/availability.py`).
- **A narrower take on returning players.** Skipping squad absences lost (ideas 5 and 6);
  skipping only absences while an injury site listed him out needs the live signal
  history, so from round 8 on.
- **Out without a return date lasts the whole half.** The model reads "out" with no
  expected return as out for every target round (`_availability`), so a player who is
  out for "a number of weeks" (Pepi, 2026-10-06) projects 0 to the end of the half and
  the golden-sub advice sells him. With Pepi back after 5 weeks, selling him lost ~118
  points instead of gaining 93. The card now says what it assumes; the fix is a
  data-fitted default length per reason, from the live signal history (round 8 on).
- **Double rounds and postponements in the explanation.** The player detail explains the
  first fixture of a round; a player with two matches shows only the first in full.

## Co-coach web

- **A golden-sub calculator** (owner, 2026-10-06): the user picks who goes out and who
  comes in, and can set an injured player's expected return, and sees the plan scored
  against keeping the bonuses, like the one-off check of 2026-10-06 (Pepi + Steijn for
  Ferri + Zechiël). A new screen: `/plan-design-review` first. The top 3 plans and the
  injury labels shipped first.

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

