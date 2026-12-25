# Design: the second-half draft (slice 8, phase mode)

Status: proposal, 2026-12-22. **P1 decided 2026-12-25: round 22 (ruleset v4, with step 1 of
the plan built). P2–P6 are open.** Previews:
`second-half-draft-board.html` in the session notes folder.

## Already planned

- The design doc (`Kevin-main-design-20260922-000020.md`, Premise 1c) plans a phase-mode
  draft: one fixed 18 over the locked rounds, each round's XI, bench and captain re-picked
  inside the solve, no golden subs assumed.
- W14 (`weekly-draft.md`): Deze week is for one round; the Draft tab is for decisions over
  several rounds and first appears with phase mode. W10 and `TODOS.md` left alternatives,
  rotation and a captain per round open for this review.
- The older flow (percent-cost questions from a nightly decision tree, sessions that expire,
  Draft as home screen) predates W2, W7 and W10. This proposal drops it.

## Reuse

- `engine.draft.phase_draft` / `DraftModel` (locks, excludes, warm start), `squad_value`.
- From the rebuild: pitch, shirts, player panel, Altijd / Vrij / Nooit kiezen, search, the
  revision check, "Alles overnemen", "Stap voor stap". The `solve` worker queue.
- New: draft storage, the multi-round view, compare, the Draft tab.

## Measured 2026-12-22

Local `topscout_demo` (made-up winter prices, October form), M1, 45M budget, 486 players:

| What | Result |
|---|---|
| Solve 22-34 / 23-34 | 8.1 s / 4.8 s, both optimal |
| The 23-34 squad scored over 22-34 | same expected points after rounding (3 other players) |
| The best 18 for round 18 alone, scored over 22-34 | 915 points worse (11 other players) |
| One-for-one swaps for a player (12 candidates) | 0.01-0.02 s, exact |
| Re-solve without one player (12 cases) | 0.9-8.5 s, all optimal |
| Without Til: best single swap / full re-solve | −385 / −274 |

Not measured: the production box.

## Open decisions, with the recommendation

- **P1 Lock round: 22** (free 18-21, locked 22-34), ruleset v4, still provisional. Scorito's
  market structure splits all three seasons we hold (2024-25 to 2026-27) into 1-4 / 5-17 /
  18-21 / 22-34. Its team deadline fell on round 22's in 2025-26 and on round 22's match day
  in 2024-25. 13-02-2027 is the Saturday of round 22's weekend. Against: gamePhase says
  2027-02-05, which is no round's deadline, and the owner earlier read the info page as 23.
  If 22 is wrong we were a week early; if 23 is wrong a team is locked unprepared.
- **P2 Playing**: swap one player by hand (instant), Altijd / Nooit kiezen plus "Opnieuw
  berekenen", up to 5 saved copies, compare two. No automatic alternatives, no percentages.
- **P3 Layout**: pitch first with "Alles" and a button per round; "Schema" (who plays when)
  behind a switch. Variant B leads with the schema.
- **P4 Relation to the weekly rebuild**: separate. Weekly choices don't carry into a draft or
  back, and a draft never changes your squad. When round 22 is next (from round 21's
  deadline, 2027-01-29) your draft becomes step 1 on Deze week, with the usual buttons.
- **P5 New numbers**: your 18 stays; points and prices update; a banner offers the new best
  18. Over budget, or a player gone: say so, never repair silently.
- **P6 Who and when**: everyone, as soon as it ships, until the lock deadline.

## Plan after the decisions

1. Ruleset v4 with tests; Deze week must not offer round 22 as an ordinary free round, nor
   golden subs before its deadline.
2. `coach/phase_draft.py` and a table for drafts (squad, choices, revision, last solve).
3. API: list, copy, rename, delete, swap, choice, recompute (background job), compare.
4. Web: Draft tab, pitch and schema, player panel, compare, states (computing, failed,
   impossible choices, over budget, player gone, stale).
5. The handover on Deze week for round 22.
6. Fast tests, slow engine tests, web tests, a check in the local app on a demo copy; with
   the owner's OK, solve time and memory on the production box.

Step 5 touches `rebuild.py` and `Week.tsx`, which the winter-round session also edits.
