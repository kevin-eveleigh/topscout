# TODOs

Open work and ideas, with the slice they belong to. Anything that changes the numbers the solver reads
goes through the identical-fold backtest gate (`topscout backtest gate`, `docs/backtest.md`)
against the current model before it ships.

## Projections (slice 6 and after)

Model v2 was worked through on 2026-09-25/26 (`docs/backtest.md`: seven ideas, the
losers too). Live since 2026-09-26: v1 plus fitted situation factors (idea 7), with v1
as a live shadow. Left:

- **Score the shadow from round 8** (`topscout backtest live`) and switch back if the
  factors do worse on live rounds (`TOPSCOUT_PROJECTION_CALIBRATION=`). Round 8
  (2026-10-16, `docs/backtest.md`): split, the factors win on start log loss and v1 on
  the top-60 mean, also with all nine matches in (start log loss 0.288 vs 0.301).
  Rounds 8-12 (2026-11-12): the same split every round; lineup advice on real squads a
  tie, a whole-market round draft −2.1% for the factors. Owner kept the factors live.
  Before the winter draft, score the phase draft both ways (live vs v1). Keep scoring
  each round.
- **A sub chance for a player an XI without its bench leaves out** (owner, 2026-11-19).
  `core.lineups` tells `not_starting` (the XI is listed, the bench isn't) from `absent`
  (the bench is listed and he isn't on it), but the model still gives both no start and
  no sub chance. Giving `not_starting` the predicted-bench sub chance is a model change:
  through the gate, and the audit's round counts first (on 2026-11-16 no bench-less
  confirmed lineup had decided anything on prod).
- **Scorito leaves a match live at 0 minutes for a day or more.** At our last fetch
  (2026-10-12, about 14:00 UTC, one to two days after kickoff) round 8's three matches
  were still live at 90+ minutes, every player at 0 minutes in `matchoverview`, while
  `matchplayerpoints` already had their points. Scorito had filled them in by
  2026-10-16, when we could look again (it had moved the API to
  sports-football.scorito.com and blocked the old host). The model, the audit and the
  live scoring leave such a match out of who plays until its minutes are in. If Scorito
  ever leaves one for good, FotMob's per-player minutes (`appearance_xg`) could stand in
  for minutes and started.
- **Refit the situation factors on more seasons** (2024-25 and 2025-26), judged on
  2026-27's live rounds, never on the folds it was fitted on.
- **Availability and lineup rules, validated.** The doubtful default (0.5), the 10-day
  horizon, the predicted-lineup nudge (halfway to 0.9 / 0.1) and the confirmed-bench sub
  chance (0.4) were set by hand: no injury or lineup history exists anywhere
  (sportsgambler keeps no archive). Refit them on the rounds captured live, from round 8,
  with `topscout audit signals`; say so plainly while there are too few. **Round 8
  (2026-10-16, 6 matches): too few to refit.** "Out" held (42 players, none started, one
  came on); doubtful with a return by kickoff: 6 players, none started, one came on
  (the default 0.5 looks high, but 6 is nothing); listed as available again: 10 players,
  20% started and 50% came on (like the ~25% start rate measured for returners); nobody
  listed: 49% started. Confirmed lineups 98% right, predicted 86%. Confirmed lineups
  appeared 10–40 min before kickoff (median 25), so the T-30 alert often comes before
  them; it did not at the one deadline match measured. Unmatched names (fixed 2026-10-16):
  "Dele Thomas" is N.E.C.'s Ayodele Thomas (a new matching rule); Ramazan Bayram (Fortuna
  Sittard) is off Scorito's market since 2026-08-10, listed apart in the audit. Neither source lists anyone
  from Telstar.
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
  points instead of gaining 93. The card now says what it assumes, and since 2026-10-17
  the golden-sub calculator lets a user try their own return round; the fix is a
  data-fitted default length per reason, from the live signal history (round 8 on).
## News layer (slice 7)

Design: `docs/designs/news-layer.md` (approved 2026-10-20, eng review the same day). Built
2026-10-21 (lanes A-G), shipped with `TOPSCOUT_NEWS_ENABLED` off; the feed stays the
owner's (`TOPSCOUT_NEWS_FEED=owner`) until it opens to friends.

- **Feed news claims into the start chances (the model hook).** Deferred from slice 7 by
  the owner (eng review D1, 2026-10-20). Trigger: several live rounds of scored claims with
  sources at `trusted`. Then pre-register in `docs/backtest.md`, win the dev metrics
  (start log loss) and don't lose the gate, like every model change. Depends on the news
  layer running and its leaderboard.

## Draft (slice 8, December)

- **Expected goals for the second-half projections** (owner, 2026-10-10). The winter
  draft picks a squad for a whole half (rounds 18–34), and over a half a player's goals
  and assists tend back toward his chances: one who scored or assisted less than his
  xG / xA in the first half should project higher for the second, an over-performer
  lower. Idea 9 (attack points blended with xG and xA) lost on one-round picks
  (`docs/backtest.md`), but a half is a different horizon and gets its own
  pre-registration before any run. Sketch: the same blend, (1 − v) × actual + v ×
  expected attack points, built at the winter deadline; fit v on 2024-25 (first half →
  second half), judge on 2025-26 by a low-noise metric (the error of each player's
  projected second-half attack points per appearance) and by the realized second-half
  points of the phase-mode draft; ship only when both are at least as good as v = 0. The
  data is in place: FotMob's per-match xG from 2024-25 on (`fixture_xg`,
  `appearance_xg`), and the blend is `model.Params.attack_xg_weight`.
- **A design review for phase mode** (owner, 2026-12-09). The weekly draft (round mode,
  rounds 18–22) is designed in `docs/designs/weekly-draft.md`; the locked squad for
  rounds 23–34 was left out on purpose. Run a short `/plan-design-review` on it once round
  mode is built, before the lock (about 12–13 February). Open there: the horizon of
  about 12 rounds, rotation pairs, a captain per round, whether alternatives come back
  (W10 left them out of round mode), and the Draft tab itself: since 2026-12-11 the
  weekly rebuild lives on Deze week and Draft is for multi-round decisions only (W14), so
  phase mode is where the Draft tab first appears.

## Co-coach web

- **If a double round ever appears** (parked, owner 2026-11-21: Scorito shouldn't have
  them). "Hoe is dit berekend?" rebuilds a player's first match only
  (`Explanation.calculation`) and prints the model's xp as its total, so in a round where
  his club plays twice the formula above that total would show one match of two. Then:
  one formula line per match, the factors of each, and "Samen" as their sum.

## Ingest

- **A reparse stamps each payload at its last sighting. Fix this before any reparse of
  lineups, deadlines or matches** (`sportsgambler.*`, `scorito.market_structure`,
  `scorito.matches`, `scorito.match_overview`). `Context.observed_at` is the payload's
  `last_seen_at`, which is right live (a page flipping back to old content is news now)
  but, on a replay, dates a page that stood unchanged at the end of that stretch. It
  touches the rows stamped with it: injury statements, lineups, deadline changes and the
  "ended" rule for matches; prices carry Scorito's own times. How long payloads stood
  unchanged on prod (2026-10-16, longest): blessuresenschorsingen 3.5 h, fcupdate 0 h
  (a new page every fetch), so injury reparses stay safe; sportsgambler.lineup 85 h (a
  predicted lineup would be dated after kickoff and read as none), sportsgambler.list
  208 h, scorito.match_overview 48 h, scorito.matches 457 h, scorito.market_structure
  385 h (a deadline change 16 days late). Fix: replay at `fetched_at`, and re-apply a
  payload that came back after the one it replaced (A, B, A again: A at B's last
  sighting, the earliest we know it was back), with tests for that order.
- **Pruning old injury pages, if storage ever needs it.** Since 2026-10-16
  blessuresenschorsingen is hashed over its injury cards (`ingest/sources/fingerprint.py`):
  a load that differs only in widgets, relative times or the days-out counter is a
  duplicate. On 2026-10-16's 30 stored copies that is 13, with no change in the cards
  lost: from about 3 GB a year to about 1.3 GB. The raw history stays for analysis and
  backtests; pruning (old payloads whose parse is settled) waits until the disk asks
  for it.

