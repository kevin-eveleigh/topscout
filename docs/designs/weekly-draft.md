# Design: the weekly draft (slice 8, round mode)

Status: design-reviewed 2026-12-09/10 (W1–W13); reworked by the owner 2026-12-11 after the
clickable prototype (W14–W16: the rebuild lives on Deze week, no Draft tab yet), with
details W17–W21 the same day. Eng review next. Round mode only; phase mode (the
second-half lock) gets its own review once round mode exists (owner, D1 2026-12-09).

**Since 2026-12-25 (ruleset v4) the lock is round 22:** the free rounds are 18–21 and the
locked ones 22–34. Read "18–22" and "23–34" below that way.

## What the plan already says

Sources: the design doc `~/.gstack/projects/kevin-eveleigh-keyup.nl/Kevin-main-design-20260922-000020.md`
(Premises 1b, Engine, Product surfaces, Constraints, Edge cases, Next Steps 8), the slice-8
prompt `Kevin-main-v3-slice8-draft-kickoff-prompt.md`, `TODOS.md` (Draft), `docs/web.md`.

- **Round mode** is the full squad rebuild in the free-change rounds of the second half:
  **18–22** under the 2026-27 ruleset (`halves.second.free_rounds`, provisional; 18–21 if
  Scorito moves round 22's deadline to Saturday 13 February). Round 18's deadline is
  2027-01-08; Scorito opens the team window around 2026-12-18.
- **The solve:** `engine.draft.round_draft`: the best 18 for one round under the
  second-half budget (45M since 2026-12-19, ruleset v3; first announced as 50M), GK 2 / DEF 5 / MID 6 / FWD 5, max 4 per club, with
  that round's best XI, bench and captain. The pool is the market as of draft time (winter
  prices, transfers, departures). xp is per round, so the opponent is priced in. A solve
  takes 0.05–0.4 s (spike).
- **The flow (design doc, one line):** horizon → solve → exact cost-ranked questions
  ("drop Pepi costs 2.1%") → locks / excludes → alternatives → **Commit to team**. During a
  draft window Draft becomes the home screen.
- **Session rules (Laravel lessons):** decisions store the numbers shown; no inherited
  locks; questions dearest-first; at most one active session per user; sessions expire.
- **Honest costs (D16):** gap 0 for cost solves; a bound range on a time limit; a noise
  band on every cost.
- **Commit:** re-validate prices and budget at commit, re-solve and show the difference if
  they moved; a `team_roster` version with source `draft_commit`; then Deze week's advice
  and alerts follow the new squad.
- **Rule amendments:** a new ruleset version expires open sessions with a notice.
- **Owner's open calls (prompt):** friends on day one or after the owner used it once; what
  the screen leads with and how much of the cost explanation a friend sees.
- **web.md principles hold:** Dutch, phone first (375 px, one column, 44 px targets),
  rules from `/api/ruleset`, tokens as listed there.

## Design review (2026-12-09)

Initial rating 2/10. The gstack designer has no OpenAI key, so the options were shown as
hand-built phone previews in the app's tokens (see What already exists).

Gaps found (each now decided below: G1 W1, G2 W2, G3 W5, G4 W3/W4, G5 W7, G6 W10, G7 W6,
G8 W8/W9, G9 W11, G10 W12):

- G1 What the Draft screen leads with, and its order.
- G2 Where Draft lives in the navigation during the free rounds, and what Deze week shows
  then.
- G3 Getting the 18 into Scorito: the change list against the current squad.
- G4 How many changes a week (every swap is typed into Scorito by hand).
- G5 Questions, locks and excludes: the interaction and the cost language.
- G6 Alternatives in round mode.
- G7 Commit: what "Commit to team" is and when it happens.
- G8 States: before the window, solving, prices moved, deadline passed, ruleset amended,
  winter prices not yet in, a player leaving.
- G9 Accessibility and the laptop column.
- G10 Friends on day one or after the owner.

### Decisions (owner, 2026-12-09)

- **W1 Order: pitch first, then the changes** (issue 1, 1B; G1). Top to bottom: the
  round header and a summary line, the new team on the pitch (the Deze week shirts, XI,
  captain, bench, tribune), then the change list (Eruit / Erin), then "Aanpassen" with
  the questions and choices. No horizon step in round mode: it is always one round.
- **W2 A third tab, "Draft"** (issue 2, 2C; G2). *Superseded by W14 (2026-12-11).* In the free rounds the tab bar is
  Deze week · Draft · Instellingen; Deze week stays as it is (news, captain, last round,
  the advice for the squad you have). The tab appears when the draft for round 18 opens
  and goes after the last free round's deadline. The design doc's "Draft becomes the home
  screen" no longer holds.
- **W3 Always the best 18, no limit on changes** (issue 3, 3A; G4). The draft shows the
  solver's best squad for the round however many changes it takes. In practice that is
  the best 15: the 3 tribune places score 0%, so they go to the cheapest players
  (€ 0,5 mln fillers) to free budget for the other 15 (owner, 2026-12-09).
- **W4 Keep your own fillers** (issue 3b, A). Among equal squads the tie-break prefers
  players already in your current squad, then the lower player id (today it is the id
  alone, `engine/src/engine/draft.py:68`, so a filler you own can be swapped for an
  equal one: a pointless change to type into Scorito). Still deterministic (D9). The
  tribune strip reads "Vulling · telt niet mee". No placeholders: the 18 are real
  players, so Deze week and the alerts know your squad.
- **W5 A saved checklist for Scorito** (issue 4, 4B; G3). Under the pitch, "Wissels in
  Scorito · 2 van 5 gedaan" with a progress bar; one row per change, paired within a
  position ("Verdediger: ~~Demircan~~ → **Dest**", clubs under it), a 44 px tick, and the
  money left after that step ("Over: € 0,4 mln"). Rows are ordered so the budget stays
  legal at every step; a step that only fits after a later one says so in amber. Ticks
  are stored on the server per draft, so leaving for the Scorito app, reloading or
  switching phones keeps them. After the changes, three ticks: the lineup (11 / 4 / 3 as
  on the pitch), the captain, the prediction.
- **W6 Adopt at once, with the details one tap away** (issue 5, 5B as amended by the
  owner; G7). The sticky bottom bar holds one split button: the main part **"Alles
  overnemen"** makes the draft your squad for the round at once (a `team_roster` version
  with source `draft_commit`; Deze week, the captain alert and the injury alerts follow
  it from then), and its side part **"Per wissel ›"** opens the W5 checklist. The
  checklist ends in the same "Alles overnemen". A later Scorito sync or screenshot import
  wins, as everywhere else ("the newest wins", web.md).
- **W7 Choices on the pitch, costs in points** (issue 6, 6A with the owner's icons; G5).
  Tap a shirt: the detail under the pitch (as on Deze week) gets a three-way control
  **Altijd kiezen** (a small lock icon) · **Vrij** · **Nooit kiezen** (a small block icon, a
  circle with a slash), and the exact cost in whole points: "Zonder Pepi: 6 punten
  minder verwacht. Dan komt Ueda (FEY) erin." A locked shirt carries the lock on the
  pitch. "Jouw keuzes" under the pitch lists them with the icons and "wissen". No
  percentages, no questionnaire. *Labels renamed in W18; carrying choices over and the
  search changed in W17 and W20.*
- **W8 States** (issue 7, approved "ok for now"; G8). As on the preview page, row 7:

  | State | Deze week shows (W14) | Actions |
  |---|---|---|
  | Before the second half's market | "Vrije wissels vanaf ronde 18" · "Scorito zet de prijzen rond 18 december klaar" · the round's deadline and "t/m ronde 22" | none |
  | Prices in, rules provisional | the draft as normal: no "Voorlopig" line (owner, 2026-12-18: Scorito's own gamePhase states the budget, 45M since the window opened; the ruleset stays provisional only for the disputed lock date) | as normal |
  | No known squad | "18 spelers kopen"; info line "We kennen je 18 van ronde 17 niet… Vul je 18 in · screenshots" | as normal; the checklist is the whole 18 |
  | Choices break a rule | red line naming the rule and the players ("dan 5 van PSV (Til, Pepi, …). Maximaal 4 per club."), choices as pills with ×, the last good team dimmed | remove a choice |
  | Recalculating after a choice | the last numbers dimmed; no spinner (a solve is under a second) | – |
  | After the deadline | the next round's draft at once (W13): "Speelronde 19 · deadline …", with one line "Ronde 18 loopt: je selectie en score staan op Deze week"; after the last free round's deadline, "Je kiest nu je vaste selectie voor ronde 23–34" (phase mode, reviewed separately) | as normal |
  | Offline or error | the last good draft stays, with "niet bijgewerkt" (as Deze week) | – |
- **W9 A newer best 18 after you adopted: a banner, never a silent change** (issue 8,
  8A). The adopted draft and its ticks stay as they are. A banner names the run's time
  and reason and the exact difference: "Nieuw voorstel (do 7 jan 14:05, nieuws over
  Godts): 1 wissel anders, +3 verwacht. Godts eruit → Ueda erin. Bekijk · Gebruiken".
  "Gebruiken" adopts the new version; ticks on changes that are still in it stay ticked.
  Before you adopt, the draft simply shows the newest best 18.
- **W10 No alternatives in round mode** (issue 9, 9A; G6). The choices on the pitch (W7)
  answer every "what if" with its cost. Revisit for phase mode, where a whole-squad
  comparison matters more.
- **W11 Accessibility and the laptop** (issue 10, approved; G9). Each shirt is a button
  whose name says everything, the choice in words ("Pepi, PSV, aanvaller, 8,9 verwacht,
  91% basis, vastgezet"); Altijd kiezen / Vrij / Nooit kiezen is a labelled radio group, its
  icons `aria-hidden`; checklist ticks are real checkboxes named after the change; "2 van
  5 gedaan" and the summary are `aria-live="polite"`; a broken rule is `role="alert"`;
  focus stays on the control after a recalculation. The split button is two buttons
  ("Alles overnemen", "Per wissel"), 48 px high; every target at least 44 px. Dark mode
  from the existing tokens; no motion. On a laptop: the same 34 rem centred column, and
  "Per wissel" reads well in a narrow window beside Scorito's site.
- **W12 Everyone at once** (Pass 7, B; G10). No owner-only switch: friends see the
  free-round rebuild on Deze week as soon as it ships (W14).
- **W13 Scorito's rules for the checklist and the next round** (Pass 7, owner's answer).
  Scorito checks the budget at **every change**, so the checklist (W5) orders its rows
  so the money left never drops below zero, and says so in amber when a step must wait
  for a later one. The team for the next round can be changed **right after a round's
  deadline**, so the next round's draft opens at that deadline (W8's last row).

### Rework after the clickable prototype (owner, 2026-12-11)

The owner tried the prototype (https://claude.ai/artifact/WdKiSpDoSHsn7Quq4b37WF) and
redrew the line between the two places: **Deze week is everything for this round; Draft is
for decisions over several rounds.** A rebuild in a free round is only for this round, so it
belongs on Deze week.

- **W14 The weekly rebuild lives on Deze week; no Draft tab for now** (supersedes W2).
  In rounds 18–22 Deze week is, top to bottom: the round header, the summary (wissels,
  verwacht t.o.v. nu, money), the best 18 on the pitch (W1, W7: tap for Altijd kiezen / Vrij /
  Nooit kiezen), the changes with their reasons (W15), Jouw keuzes, **Kapitein en
  voorspelling**, Opstellingsnieuws, then Huidige / Vorige ronde. The sticky split button
  (W6) and "Per wissel" (W5) are unchanged. The tab bar stays Deze week · Instellingen. A
  Draft tab comes back with phase mode (the lock for rounds 23–34), which is reviewed on
  its own (TODOS.md). W8's states and W9's banner now show on Deze week; at a deadline Deze
  week moves to the next round's rebuild, with the running round under Huidige ronde (W13).
- **W15 Each change says why, in a few words.** Under each Eruit → Erin row: the reason,
  with the availability dot where news drove it: "Trenskow geblesseerd (enkel)", "Hato
  geschorst", "Steijn twijfelachtig (ziek)", or the gain when it is just a better pick:
  "Pepi +12 verwacht · thuis tegen HEE". A change from your own choice says "jouw keuze".
  The system drops players on negative news by itself; the reason is how you see it.
- **W16 "Nieuws over je spelers" is hidden in the free rounds only.** In rounds 18–22 the
  rebuild already acts on that news (W15). In the other rounds the squad is fixed and the
  section stays. Opstellingsnieuws stays in all rounds.

Details after the reworked prototype (owner, 2026-12-11):

- **W17 Locks and blocks carry over to the next round by default.** Your Altijd / Nooit
  kiezen choices stay until you remove them; each pill from an earlier round says so
  ("Til · uit ronde 17"). Replaces W7's "Vorige week … overnemen". A choice for a player
  who is no longer in the game (transferred out of the league) drops off with a note.
- **W18 The labels are Altijd kiezen / Vrij / Nooit kiezen** (were Moet erbij / Niet
  kiezen). The cost lines use the same words: "Altijd kiezen kost 5 punten minder
  verwacht", "Nooit kiezen kost 6 punten minder verwacht. In zijn plaats: Lauritsen (SPA)."
- **W19 "Jouw keuzes: altijd en nooit kiezen" sits right under the player panel**, above
  the change list, so a choice and its list are together. Below it the line "Je keuzes
  gaan mee naar de volgende ronde, tot je ze weghaalt."
- **W20 Choosing by hand.** Two ways: (1) in the player panel, after "Dan komt Ueda (FEY)
  erin.", a link **"Zelf een ander kiezen"** opens the other candidates for that spot, each
  with its cost in points ("Bakker −5"); picking one sets him to Altijd kiezen (and lifts an
  earlier Altijd kiezen in that same spot). (2) Under Jouw keuzes a search field "Speler
  zoeken, ook buiten je 18" finds any player; tapping one opens the same panel ("Ueda erbij:
  1 punt minder verwacht, in plaats van Godts") to set Altijd or Nooit kiezen. The engine
  needs nothing new: a hand pick is a lock (T2 returns the candidates per spot).
  *Eng review (D6): a hand pick also puts the tapped player on Nooit kiezen, so the swap is
  literal; both show in Jouw keuzes.*
- **W21 "Je huidige 18" becomes your 18 of the last round**, the same basis as Vorige
  ronde: "Wissels t.o.v. je 18 van ronde 17 · aanpassen", "verwacht t.o.v. ronde 17". The
  "aanpassen" link opens the existing Kies je 18 / screenshot import for that round, for
  when the synced team is wrong. Vorige ronde says "Met die 18 vergelijken we de wissels
  hierboven."

### Rework after the local demo (owner, 2026-12-13)

The owner tried the build on a local copy of the dev data moved to round 18
(`scripts/demo_free_round.py`, kept local) and the preview
`~/.gstack/projects/kevin-eveleigh-topscout/designs/weekly-draft-20261213/flow-v2.html`.
Scorito's own text on the winter break: "Tijdens de winterstop worden de teams namelijk
volledig leeggegooid. Iedereen krijgt met eenzelfde budget de kans om een nieuw topteam
samen te stellen voor de tweede seizoenshelft."

- **W22 Round 18 starts empty** (replaces R12/D14's koop rows for the first free round).
  Scorito empties every team in the winter break, so the first free round of a half has no
  changes from the last round: you buy 18 players with the full budget. The list is "Je
  nieuwe 18 · alles opnieuw kopen", by position, and a player who was in your 18 of the
  last round gets a small **weer** tag so you recognise him. Money order doesn't matter (the
  18 fit together); the checklist goes by position.
- **W23 Rounds 19–22: prices change, and Scorito removes only players whose price rose.**
  They lead the change list as "weg · € oud → nieuw" with "terugkopen" when he is still the
  pick, or the player who replaces him. A player whose price fell stays in your team. This
  is the rule the rebuild already had for risen players (R12), now for every free round
  after the first.
- **W24 Two steps on Deze week, the weekly words.** Step 1 "Je 18 voor ronde N": summary,
  pitch with Altijd / Vrij / Nooit kiezen, Jouw keuzes, the change (or buy) list, and under
  it a normal row "Alles overnemen" | "Stap voor stap ›" (the sticky bar is gone, W6
  changed). Step 2 "Je opstelling ronde N" opens once your 18 is in TopScout: the usual
  weekly opstelling for that 18 (Advies / Mijn opstelling, Wijzigen, "Staat dit zo in
  Scorito?" Ja, opgesteld / Anders…), then Kapitein en voorspelling with the Wedstrijd van
  de week. Before that it shows a dashed note. Opstellingsnieuws, Vorige / Huidige ronde with
  Alle rondes and Wijzigen, and the footer stay as in every week.
- **W25 "Per wissel" becomes "Stap voor stap", in the same two steps**: 1 · Spelers (tick
  them off; money left), 2 · Opstelling (the lineup to set in Scorito, with formation,
  captain and the match pick, "Ja, opgesteld" / "Anders…"). Replaces W5's "Daarna" ticks.
- **W26 Je 18 wijzigen with Eruit / Erin** once your 18 is in TopScout: for when you bought
  someone else in Scorito. Tap who went out, then who came in (same position; who doesn't
  fit the money or the club limit is greyed out). It saves your squad, so the opstelling
  advice follows.
- **W27 The Wedstrijd van de week comes from the rebuild's own run**, not from the advice
  for your old 18, which a free round may not have.

### What these decisions replace

The design doc's round-mode flow is superseded where the decisions say so: "Draft becomes
the home screen" (W2), the dearest-first questions in percent with a noise band (W7, in
whole points; the cost solves stay exact, gap 0), alternatives (W10), and "Commit to team"
(W6, "Alles overnemen"). Still standing: decisions store the numbers shown, at most one
open draft per user, re-validate prices and budget at adopt and show the difference if
they moved, a new ruleset version expires an open draft with a notice.

### The screen, top to bottom (W1, W5, W6, W7, W14)

Order (W19, W21): header, summary, pitch, player panel, Jouw keuzes + search, "Wissels t.o.v.
je 18 van ronde 17 · aanpassen" with reasons, Kapitein en voorspelling, Opstellingsnieuws,
Huidige / Vorige ronde.

```
 Deze week (rounds 18-22, W14)             Per wissel ›
 ┌───────────────────────────────┐        ┌───────────────────────────────┐
 │ Speelronde 18 · deadline vr 8 jan     │ ‹ Deze week                    │
 │ 5 wissels · +38 · € 49,6 van 50 mln   │ Wissels in Scorito · 2 van 5   │
 │ ┌ pitch: XI (C), lock badges ┐ │      │ ▓▓▓▓░░░░░░                      │
 │ └ Bank (50%) · Vulling (0%)  ┘ │      │ [✓] Aanvaller: Pepi → Godts  € │
 │ [tapped shirt detail]          │      │ [ ] Verdediger: X → Dest     € │
 │  Altijd · Vrij · Nooit kiezen  │      │ Daarna: opstelling, kapitein,  │
 │  "Zonder Pepi: 6 punten minder"│      │         voorspelling           │
 │  · Zelf een ander kiezen (W20) │      │                                │
 │ Jouw keuzes + zoeken (W17-W20) │      │                                │
 │ Wissels t.o.v. ronde 17 + reden│      │                                │
 │ ┌ Alles overnemen │ Per wissel ›┐     │ [ Alles overnemen ]            │
 │ Deze week · Instellingen        │     └───────────────────────────────┘
 └───────────────────────────────┘
```

### The journey (Pass 3)

| Step | User does | User feels | Plan specifies |
|---|---|---|---|
| 1 | Opens Deze week in a free round | curious: "what would the best team be?" | W14 the rebuild is Deze week; W8 before-prices state says when |
| 2 | Sees the new 18 on the pitch and "+38" | confident, it's the familiar pitch | W1 order, summary line |
| 3 | Taps a player they doubt | in control | W7 detail, cost in points, lock/block |
| 4 | Taps "Alles overnemen" or "Per wissel ›" | relief: one tap or a guided list | W6 split button |
| 5 | Switches to Scorito, ticks changes one by one | never lost, never over budget | W5 saved ticks, money per step, W13 order |
| 6 | News changes the numbers on Thursday | not ambushed | W9 banner with the exact diff |
| 7 | Deadline passes | done; next round already waits | W8 last row, W13 |

### Pass ratings

| Pass | Before | After | Note |
|---|---|---|---|
| 1 Information architecture | 1 | 9 | W1, W2, W10 |
| 2 States | 2 | 8 | W8, W9 |
| 3 Journey | 2 | 8 | storyboard above; W5, W6, W9 |
| 4 AI slop | 6 | 8 | reuses the pitch, shirts, list rows; no new card grids. No issues raised |
| 5 Design system | 5 | 8 | docs/web.md tokens; new parts are the split button, the lock and block icons (W7) and the checklist rows, all from existing tokens. No further issues |
| 6 Responsive and accessibility | 1 | 8 | W11 |
| 7 Open decisions | – | – | W3, W4, W12, W13 decided; none open |

## NOT in scope

- Phase mode (the lock for rounds 23–34): its own design review, TODO added (D16).
- Alternatives: left out of round mode (W10); revisit in phase mode.
- A limit on changes per week (W3 chose always the best 18).
- Placeholder fillers (W4 chose real players).
- An owner-only rollout switch (W12 chose everyone at once).
- Writing to Scorito: TopScout can't; the checklist is the handoff (W5).

## What already exists

- The pitch, `Shirt` kits and shirt detail of Deze week (`web/src/pages/Week.tsx`,
  `web/src/components/Shirt.tsx`, `web/src/styles.css`): reused for the Draft pitch.
- The tab bar and the 34 rem column (`web/src/App.tsx`, docs/web.md).
- The golden-sub calculator's Eruit / Erin rows and "Ik heb dit gedaan" (`GoldenSubs.tsx`):
  the pattern for the checklist rows.
- `team_roster` with source `draft_commit` (migration 0007): the adopt target (W6).
- `engine.draft.round_draft` with `locks` and `excludes`, `decisions.decision_cost` for the
  cost in points (W7).
- The "niet bijgewerkt" and amber/red banner patterns (docs/web.md).
- The preview page: https://claude.ai/artifact/FaRbbrJd5J8mwkkpXfSr9E (private; local copy
  `~/.gstack/projects/kevin-eveleigh-topscout/designs/weekly-draft-20261209/previews.html`).

## Implementation Tasks

Synthesized from this review's decisions. Effort assumes feature work at ~30x.

- [ ] **T1 (P1, human: ~3h / CC: ~15min)** — engine — Tie-break prefers players already in the current squad, then id (W4)
  - Surfaced by: issue 3b — a filler you own could be swapped for an equal one
  - Files: `engine/src/engine/draft.py`, `engine/tests/`
  - Also `_canonical` (draft.py:191-216): swap only to a twin ranking higher in owned-first order (R1, D2)
  - Regression contract (R7, D8): with no owned set, `test_determinism.py`, `test_draft_properties.py` and the run365 golden pass unmodified
  - Verify: a test where two € 0,5 mln fillers tie keeps the owned one, after the twin swap too; `uv run pytest -m "not slow"` plus the slow engine tests
- [ ] **T2 (P1, human: ~2d / CC: ~1h)** — api — Round draft endpoint: solve for the open round against the current squad with the user's locks and excludes; return the squad, the change list ordered by net cost ascending (always budget-legal, W13) with a reason per change (W15), the summary, per-player cost in whole points, and the next candidates per spot with their cost for "Zelf een ander kiezen" (W3, W7, W20); costs and candidates come from their own endpoints on tap, cached per (run, choices) (R8, D9); the comparison base is the user's 18 of the last round (W21)
  - Surfaced by: issues 3, 6, Pass 7
  - Files: `topscout/src/topscout/api/coach.py` (or a new `api/draft.py`), `topscout/tests/`
  - Departed players are excluded from the solve and sold with "niet meer in de Eredivisie" (R2, D3); carried choices on players not in the pool are dropped with a note (W17, finding 3)
  - Changes pair by price within a position; reason priority departed > out/doubtful > jouw keuze > "+N verwacht · thuis/uit tegen X" (R6, D7)
  - Hand pick = Altijd kiezen on the candidate + Nooit kiezen on the tapped player; top 5 candidates by single-swap value, each costed by an exact solve (R5, D6)
  - Solved inside the request, 5 s limit, pool cached per run, last draft shown "niet bijgewerkt" on failure (R4, D5)
  - The base 18 is the roster newest at the previous round's deadline, frozen; "aanpassen" replaces it (R3, D4)
  - Winter repricing: base players whose price rose are gone (Scorito drops them); their places are "koop" rows ("Prijs gestegen: door Scorito uit je team gehaald"), money left starts from the kept players' new prices (R12, D14)
  - Kept players that `calculator.unavailable` marks out or doubtful carry their status and news line in the response (R13, D15)
  - `GET .../rebuild/cost?player=` (one exact `decision_cost`) and `GET .../rebuild/candidates?player=` (D6's top 5, exact costs), cached per (run, choices), same 5 s limit and fallback as R4; pattern: `/team/golden-subs/candidates` (api/coach.py:978) (R8, D9)
  - Verify: API tests for no squad (18 buys), a broken rule (named players), provisional ruleset, a departed filler sold, a carried lock on a departed player dropped, a risen base player as a "koop" row with the right money, cost endpoint equals a fresh solve and hits the cache on repeat, a timeout falls back
- [ ] **T3 (P1, human: ~1.5d / CC: ~45min)** — data — Draft record per user and round: version, choices, ticks; "Alles overnemen" writes a `team_roster` version (`draft_commit`) after re-validating prices; a newer best 18 after adopt is a banner, never a silent change; locks and blocks are stored per user and carry into the next round until removed (W5, W6, W9, W17)
  - Surfaced by: issues 4, 5, 8
  - Files: a new migration in `topscout/src/topscout/migrations/versions/`, `topscout/src/topscout/core/models.py`, the API module of T2, `topscout/src/topscout/coach/round_selection.py`
  - `round_rebuild.revision` increases on every change; writes send the revision they saw; a stale one gets 409 ("Bijgewerkt op een ander apparaat"); adopt carries the revision shown and is refused after the round's deadline, rechecked after the solve (R11, D12; W13)
  - Checklist steps = the best 18 minus the done squad (frozen base + ticked changes); done ticks stay as "gedaan" (R9, D10)
  - Adopt clears a hand-entered lineup for that round that holds a player not in the new 18 (players and captain; prediction kept) and says "Je opstelling voor ronde 18 is gewist: je team is veranderd." (R10, D11)
  - Verify: tests for ticks surviving a reload, adopt, A→B ticked then a proposal with A→C gives "B→C" and back to A gives "B→A", a stale tick and a stale adopt get 409, a late adopt is refused, adopt with a sold captain entered clears it and the captain alert uses the advice, a lineup of kept players stays
- [ ] **T4 (P1, human: ~2d / CC: ~1h)** — web — The free-round rebuild on Deze week: pitch with lock badges, shirt detail with Altijd kiezen (lock) · Vrij · Nooit kiezen (block), the cost line and "Zelf een ander kiezen", Jouw keuzes (carried over, W17) with player search right under the panel, change list against the last round's 18 with reasons and "aanpassen", split button, then Kapitein en voorspelling; "Nieuws over je spelers" hidden in rounds 18–22 (W1, W6, W7, W14–W21)
  - Surfaced by: issues 1, 5, 6; rework 2026-12-11
  - Files: `web/src/pages/Week.tsx` (a new `web/src/pages/WeekRebuild.tsx` for the free-round part), `web/src/styles.css`, `web/src/api`
  - Regression contract (R7, D8): new `web/src/week.ui.test.tsx`, round 17 renders as today with "Nieuws over je spelers", round 18 renders the rebuild without it
  - The player panel fetches its cost line and candidates on tap, with a short wait state (R8, D9); kept out/doubtful players show the red/amber dot and the news line in the panel (R13, D15); a 409 reloads with "Bijgewerkt op een ander apparaat" (R11)
  - Verify: vitest UI tests; the preview page side by side at 375 px
- [ ] **T5 (P1, human: ~1d / CC: ~30min)** — web — "Per wissel" checklist: progress, a 44 px tick per change saved on the server, money left per step, amber only when ticks go out of order, then lineup, captain and prediction (W5, W13)
  - Surfaced by: issue 4
  - Files: a new `web/src/pages/RebuildSteps.tsx`, a route in `web/src/App.tsx`
  - Rows come from the done squad (R9): done steps read "gedaan", open steps follow; risen players dropped by Scorito show as "koop" rows (R12); the cleared-lineup message from adopt shows above lineup and captain (R10)
  - Verify: vitest; ticks survive a reload; a proposal after ticks shows the right open steps
- [ ] **T6 (P1, human: ~1d / CC: ~30min)** — web — The states of W8 and the W9 banner on Deze week, and the next round's rebuild from each deadline (W13, W14)
  - Surfaced by: issue 7, Pass 7
  - Files: `web/src/pages/WeekRebuild.tsx`, the API of T2
  - Verify: a UI test per state row
- [ ] **T7 (P2, human: ~4h / CC: ~20min)** — web — Accessibility of W11: shirt button names with the choice in words, radio group, checkbox names, live regions, `role="alert"`, focus kept after a recalculation, dark mode
  - Surfaced by: issue 10
  - Files: `web/src/pages/WeekRebuild.tsx`, tests
  - Verify: Testing Library queries by role and name; a keyboard-only walk-through

## Design Review Completion Summary

```
  +====================================================================+
  |         DESIGN PLAN REVIEW — COMPLETION SUMMARY                    |
  +====================================================================+
  | System Audit         | no DESIGN.md; docs/web.md is the system     |
  | Step 0               | 2/10; round mode, all 7 passes              |
  | Pass 1  (Info Arch)  | 1/10 → 9/10 after fixes                     |
  | Pass 2  (States)     | 2/10 → 8/10 after fixes                     |
  | Pass 3  (Journey)    | 2/10 → 8/10 after fixes                     |
  | Pass 4  (AI Slop)    | 6/10 → 8/10 after fixes                     |
  | Pass 5  (Design Sys) | 5/10 → 8/10 after fixes                     |
  | Pass 6  (Responsive) | 1/10 → 8/10 after fixes                     |
  | Pass 7  (Decisions)  | 4 resolved, 0 deferred                      |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (6 items)                           |
  | What already exists  | written                                     |
  | TODOS.md updates     | 1 item added (phase-mode review)            |
  | Approved Mockups     | 0 designer images; HTML previews used       |
  | Decisions made       | 21 in the plan (W1-W21; W2 superseded)      |
  | Decisions deferred   | 0                                           |
  | Overall design score | 1/10 → 8/10                                 |
  +====================================================================+
```

Unresolved decisions: none.

## Eng review (2026-12-11)

Target: this plan (docs/designs/weekly-draft.md, W1–W21, T1–T7), checked against
`engine/src/engine/draft.py`, `engine/src/engine/decisions.py`, `engine/src/engine/tree.py`,
`topscout/src/topscout/coach/teams.py`, `coach/recommend.py`, `api/coach.py`, `core/models.py`.

### Scope record

feature answers: none proposed (every W item is an owner decision of 2026-12-09/11);
structure: B, Smaller arrangement (D1, owner 2026-12-11); accepted scope: all of W1–W21 and
T1–T7, arranged as: rebuild rules in a new `topscout/src/topscout/coach/rebuild.py` (base
squad, solve, reasons, costs, adopt), thin endpoints in `api/coach.py`, one new
`round_rebuild` table (team, round, adopted squad, run id, ticks) plus a `rebuild_choices`
JSONB column on `team` (carried-over locks and blocks, W17), web as planned (`Week.tsx`,
new `WeekRebuild.tsx`, new `RebuildSteps.tsx` with a route); pending remedies: none (R1 approved, D2; R2 approved, D3).

Scope Challenge result: scope accepted as-is (a smaller arrangement, no feature cut).

### Scope Challenge findings

1. [P1] (confidence: 9/10) `engine/src/engine/draft.py:191-216` (in-host): T1 changes only
   the MIP tie-break (`draft.py:68-70`, "Prefer lower player ids among equal squads"), but
   after every solve `_canonical` swaps a chosen player for a lower-id twin with the same
   position, price and xp: `for inn in sorted(m for m in members if m not in chosen): if inn
   > out or inn in excludes: continue`. The € 0,5 mln fillers with 0 xp are exactly such
   twins, so an owned filler would still be swapped for a lower-id one: the change W4 exists
   to prevent.
2. [P1] (confidence: 8/10) `topscout/src/topscout/coach/teams.py:180-196` (in-host):
   `squad_pool` keeps the squad's players who left the market, at their last price, xp 0
   ("they can go, never come back"). For the lineup that is right; in a rebuild a 0-xp
   player at € 0,5 mln is an ideal filler, and W4's owned-first tie-break would keep him: the
   draft would say keep a player Scorito no longer lists.
3. [P2] (confidence: 9/10) `engine/src/engine/draft.py:42-44` (in-host): `DraftProblem`
   raises `ValueError` for a lock or exclude not in the pool. W17 carries choices across
   rounds, so a choice on a player who has since left would fail the solve. W17 already
   decides the behavior ("drops off with a note"); carried into T2 as required proof of that
   approved contract (test: a carried lock on a departed player is dropped with a note, the
   solve runs). No question needed.

### Section 1, Architecture

```
 GET /api/week (free round)            POST /api/rebuild/choice      POST /api/rebuild/adopt
        │                                      │                             │
        ▼                                      ▼                             ▼
 coach/rebuild.py ── base 18 = roster newest at last deadline (R3) ── team.rebuild_choices (W17)
        │   pool: squad_pool(run) cached per run (R4); departed -> excludes (R2); choices off-pool dropped (f3)
        ▼
 engine.round_draft(owned-first tie-break, R1) ── 5 s limit ── None -> name the broken rule (W8)
        │                                         timeout -> stored draft, "niet bijgewerkt" (R4)
        ▼
 changes: pair by price per position (R6) -> reasons (R6) -> order by net cost (W13)
        │
        ├─> round_rebuild (last draft, adopted squad + run id, ticks)
        └─> adopt: commit_roster(source="draft_commit") -> queue_advice -> Deze week, alerts follow
```

Findings: A1 base squad (R3, D4: B), A2 solve location (R4, D5: A), A3 hand pick (R5, D6: A).
Security: every new endpoint sits behind `current_user` and reads only the caller's team; no
new public surface. No issues. Distribution: no new artifact (same image). No issues.
Dispositions: A1 accepted (D4, B); A2 accepted (D5, A); A3 accepted (D6, A).

### Section 2, Code quality

1. [P2] (confidence: 8/10) plan W15/W5 (in-host): reason priority and pairing undefined (R6).
2. [P3] (confidence: 8/10) `topscout/src/topscout/coach/calculator.py:234-251` (in-host): the
   broken-rule state (W8) should not reuse `rule_breaks`: it lets a club exceed the limit when
   the squad already held that many (`limit = max(ctx.rules.max_per_club, held[club])`), a
   golden-sub rule that does not apply in a free round. The rebuild checks its own lock set
   (per club > max, per position > need, locked prices > budget) and names the players, as W8
   requires; approved behavior, so no question. `calculator.unavailable` (calculator.py:76-87)
   is reused for reasons as is.
Dispositions: 1 accepted (D7, A); 2 carried into T2 as implementation of W8.

### Section 3, Tests

```
CODE PATHS                                              USER FLOWS
[+] engine/draft.py (T1)                                [+] Free round, Deze week
  ├── owned-first MIP tie-break      [GAP] unit          ├── [GAP] opens: pitch, changes+reasons, captain
  ├── _canonical owned-first         [GAP] unit          ├── [GAP] tap shirt -> Altijd/Nooit -> new 18
  └── no owned set = today           [★★★ determinism,   ├── [GAP] Zelf een ander kiezen -> literal swap
                                       golden, props]    ├── [GAP] search a player outside the 18
[+] coach/rebuild.py (T2, T3)                           ├── [GAP] [→E2E] Alles overnemen -> Deze week,
  ├── base 18 at last deadline (R3)  [GAP]              │         alerts follow (draft_commit roster)
  ├── departed -> excluded (R2)      [GAP]              ├── [GAP] Per wissel: ticks survive reload,
  ├── off-pool choice dropped (f3)   [GAP]              │         amber out of order (W5, W13)
  ├── infeasible -> named rule (W8)  [GAP]              └── [GAP] newer best 18 -> banner, ticks kept (W9)
  ├── timeout -> stored draft (R4)   [GAP]              [+] Other rounds
  ├── pairing + reasons (R6)         [GAP]              └── [GAP] Deze week as today, player news shown
  ├── hand pick lock+block (R5)      [GAP]              [+] States (W8)
  ├── adopt -> commit_roster         [★★ commit_roster   └── [GAP] before prices, provisional, no squad,
  │                                    in test_coach_teams]         broken, after deadline
  └── choices carry over (W17)       [GAP]
COVERAGE: 1/22 paths tested | GAPS: 21 (1 E2E) | LLM: none touched, no eval
```

Required proof of approved behavior (no question needed): one test per GAP above, named in
T1–T7 and the test plan artifact. Regression contract: R7 below.

## Decision ledger

### R1: T1 also makes `_canonical` prefer owned players
Finding: 1, P1, confidence 9/10, `engine/src/engine/draft.py:191-216`, in-host
Plan baseline: T1 "Tie-break prefers players already in the current squad, then id (W4)",
files `engine/src/engine/draft.py`, `engine/tests/`; it names only `draft.py:68` (the MIP cost).
Runtime evidence: static read: `_canonical` (draft.py:191-216) swaps chosen players for
lower-id twins after every solve; twins are grouped by (position, price, xp bytes), which
all 0-xp € 0,5 mln fillers of one position share.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1 owned-first in `_canonical` | id order only (T1 silent) | owned first, then id, in both the MIP cost and `_canonical`; test with owned twin fillers | MIP cost only, as T1 reads today |
| R2 exclude departed players | pending | pending | pending |

Question D2:
D2 — Make the post-solve twin swap respect "keep your own fillers" too?
Project/branch/task: TopScout main, slice 8 weekly rebuild, task T1 (W4).
ELI10: After the solver picks a squad, a cleanup step (`_canonical`, draft.py:191) swaps any
player for an identical twin with a lower id: same position, same price, same expected
points. Your € 0,5 mln tribune fillers all look identical to it. So even with T1's new
tie-break, the cleanup would swap your own filler for someone else's, and you'd get a
pointless change to type into Scorito. W4 exists to stop exactly that.
Stakes if we pick wrong: every free round shows 1 to 3 needless filler swaps in the checklist.
Recommendation: A because it is the only way W4 actually holds; the extra work is a few lines.
Completeness: A=10/10, B=4/10
Pros / cons:
A) Owned first, both places (recommended)
  ✅ W4 holds: an owned filler is never swapped for an equal one, after the solve too
  ✅ Still deterministic (D9): owned first, then lowest id, the same on every run
  ❌ `_canonical` needs the owned set passed in, a small change to DraftModel's fields
B) MIP cost only, as written
  ✅ Smallest change: one line in the tie-break cost at draft.py:68-70
  ❌ The cleanup undoes it for twin fillers, so W4 fails in the very case it was made for
Net: A costs a few extra lines and is the only version where W4 is true.
Header: Twin swap
Options:
A) Owned first, both places (recommended)
T1 passes the current squad into DraftModel; the MIP tie-break ranks owned players first,
then id; `_canonical` swaps a player only for a twin that ranks higher in that same order
(so an owned player is never swapped out for an unowned twin). Test: two owned € 0,5 mln
fillers and lower-id unowned twins stay owned; existing determinism tests still pass.
Human ~3h / CC ~15 min. Low risk; no maintenance beyond the existing tie-break.
B) MIP cost only, as written
T1 changes only the tie-break cost at draft.py:68-70; `_canonical` keeps swapping to lower
ids. Human ~2h / CC ~10 min. W4 fails for twin fillers.

State: approved
Actual answer: A) Owned first, both places (owner, D2, 2026-12-11)
Accepted scope: T1 passes the current squad into DraftModel; the MIP tie-break ranks owned
players first, then id; `_canonical` swaps a player only for a twin ranking higher in that
order. Test: owned € 0,5 mln twin fillers stay owned; determinism tests still pass.
History: none

### R2: The rebuild excludes players who left the market
Finding: 2, P1, confidence 8/10, `topscout/src/topscout/coach/teams.py:180-196`, in-host
Plan baseline: T2 "solve for the open round against the current squad with the user's locks
and excludes"; the pool is not specified.
Runtime evidence: static read: `squad_pool` appends the squad's departed players
(`gone = [p for p in squad if p not in market]`) at their last listing; with no xp row they
project 0. Whether Scorito still lists such a player in a team is unknown (not probed).
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1 owned-first in `_canonical` | approved (D2, A) | approved (D2, A) | approved (D2, A) |
| R2 exclude departed players | unspecified | the rebuild passes `gone` as excludes: a departed player is always "eruit", with the reason "niet meer in de Eredivisie" | the solver may keep a departed player |

Question D3:
D3 — Should the rebuild always sell players who left the league?
Project/branch/task: TopScout main, slice 8 weekly rebuild, task T2.
ELI10: The pool the solver sees includes your players who left the Eredivisie, at their
last price and 0 expected points, so the lineup still works with them. In a rebuild, a
0-point player at € 0,5 mln looks like a perfect tribune filler, and the new "keep your own"
rule (D2) makes the solver prefer him. The draft could tell you to keep a player Scorito
no longer has, or whom you cannot buy back later.
Stakes if we pick wrong: a rebuild that keeps a departed player, with a checklist that no
longer matches Scorito.
Recommendation: A because a departed player can't score and may not exist in Scorito; one
set passed into the solve fixes it.
Completeness: A=10/10, B=3/10
Pros / cons:
A) Always sell them (recommended)
  ✅ The draft never keeps a player who left; the change says "niet meer in de Eredivisie"
  ✅ One line in coach/rebuild.py (the `gone` list is already returned by squad_pool)
  ❌ Costs a buy if Scorito somehow still lets you keep him as a 0-point filler
B) Leave it to the solver
  ✅ No code; a departed € 0,5 mln player could stay as a free filler
  ❌ Relies on Scorito still listing him; if not, the checklist and Scorito disagree
Net: A trades a rare free filler for a draft that always matches Scorito.
Header: Departed
Options:
A) Always sell them (recommended)
coach/rebuild.py passes `squad_pool`'s `gone` players to `round_draft` as excludes; each
appears as a change with the reason "niet meer in de Eredivisie". Test: a squad with a
departed € 0,5 mln filler gets him sold. Human ~1h / CC ~5 min. Low risk.
B) Leave it to the solver
No exclude; a departed player may be kept as a 0-xp filler. No work. Risk: the draft keeps
a player Scorito no longer lists.

State: approved
Actual answer: A) Always sell them (owner, D3, 2026-12-11)
Accepted scope: coach/rebuild.py passes `squad_pool`'s `gone` players to `round_draft` as
excludes; each shows as a change with the reason "niet meer in de Eredivisie". Test: a squad
with a departed € 0,5 mln filler gets him sold.
History: none

### R3: What "your 18" (the comparison base) is
Finding: A1 (Section 1), P1, confidence 9/10, `topscout/src/topscout/coach/teams.py:76-82`, in-host
Plan baseline: W21 "Wissels t.o.v. je 18 van ronde 17 · aanpassen"; the link "opens the
existing Kies je 18 / screenshot import for that round"; T2 "the comparison base is the
user's 18 of the last round".
Runtime evidence: static read: `current_roster` is the newest roster by `created_at`
(teams.py:76-82); `commit_roster` (teams.py:113-149) makes every squad change, the picker and
a draft commit included, a new newest roster. So after "Alles overnemen" (a `draft_commit`
roster) the newest roster IS the draft, and a base read as "current roster" shows 0 changes.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1, R2 | approved (D2, D3) | unchanged | unchanged |
| R3 base squad | undefined in code terms | the newest roster that is not a `draft_commit` (what Scorito holds, as far as TopScout knows); label "je 18 van ronde 17" until a sync, import or picker save after that deadline, then "je team in Scorito (bijgewerkt <tijd>)"; "aanpassen" saves through the picker as today and becomes the base | the roster that was newest at the previous round's deadline, frozen; "aanpassen" must write a roster dated before that deadline |

Question D4:
D4 — Which 18 do the changes compare against?
Project/branch/task: TopScout main, slice 8 weekly rebuild, W21 and T2.
ELI10: TopScout keeps your squad as versions; the newest one is "your team". Adopting the
rebuild ("Alles overnemen") saves the draft as the newest version, so if the base were simply
"your team", the change list would drop to 0 the moment you adopt, before you typed anything
into Scorito. So the base has to be defined. Either: what Scorito really holds (your last
sync, screenshot or picker save, never TopScout's own adopt), or a frozen copy of your team at
last round's deadline.
Stakes if we pick wrong: the checklist empties after adopting, or "aanpassen" can't fix a
wrong base without rewriting history.
Recommendation: A because it matches what you type changes into, "aanpassen" works with the
picker as it is, and a mid-week sync after doing some changes shortens the list to what's left.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) What Scorito holds (recommended)
  ✅ Adopting never empties the list; "aanpassen" is the existing picker, no special case
  ✅ A sync after typing 2 of 5 changes leaves the 3 still to do, matching Scorito
  ❌ The header wording changes after such a sync ("je team in Scorito"), not always "ronde 17"
B) Frozen at last deadline
  ✅ The list always shows all of this week's changes against one fixed 18, as W21 words it
  ❌ "aanpassen" must save a roster dated before the deadline, rewriting history others read
  ❌ A mid-week sync is ignored, so ticks are the only record of what's done
Net: A follows reality and reuses the picker; B keeps W21's exact wording at the cost of backdated rosters.
Header: Base 18
Options:
A) What Scorito holds (recommended)
coach/rebuild.py takes the newest roster whose source is not `draft_commit` as the base.
Header "Wissels t.o.v. je 18 van ronde 17" while that roster predates the last deadline; after a
sync, import or picker save it reads "Wissels t.o.v. je team in Scorito (bijgewerkt di 14:05)".
"aanpassen" opens Kies je 18 / screenshots, which save a `manual`/`import` roster that becomes
the base. Ticks on changes no longer in the list drop. Tests: adopt keeps the list; a sync with
2 changes done leaves 3; aanpassen moves the base. Human ~4h / CC ~20 min.
B) Frozen at last deadline
The base is the roster that was newest at the previous round's deadline. "aanpassen" saves a
roster with `created_at` just before that deadline (or a new `base_for_round` field). Mid-week
syncs don't change the base. Human ~6h / CC ~30 min; a backdated roster can confuse
RoundSelection and Recommendation history.

State: approved
Actual answer: B) Frozen at last deadline (owner, D4, 2026-12-11)
Accepted scope: the base is the roster that was newest at the previous round's deadline;
mid-week syncs don't change it; adopting doesn't change it. "aanpassen" saves a corrected
base either as a roster with `created_at` just before that deadline or through a new
`base_for_round` field: the option named both, so T3 picks one (the review notes the field
leaves RoundSelection and Recommendation history untouched). Tests: adopt keeps the list; a
mid-week sync leaves the base; aanpassen replaces the base.
History: none

### R4: Where the rebuild's solve runs
Finding: A2 (Section 1), P2, confidence 8/10, `topscout/src/topscout/coach/teams.py:93-98`, in-host
Plan baseline: W8 "Recalculating after a choice: the last numbers dimmed; no spinner (a solve
is under a second)"; T2 names an endpoint, not where the solve runs.
Runtime evidence: static read: the weekly advice is solved by the worker (`queue_advice` ->
job `recommend_team`, teams.py:93-98); API endpoints are plain `def` (run in FastAPI's
threadpool), e.g. `set_squad` api/coach.py:767-778. Round-draft solve time 0.05-0.4 s
[measured: the 2026-09 spike, plan line 22]; not re-measured on the prod box.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1–R3 | approved (D2–D4) | unchanged | unchanged |
| R4 solve location | unspecified | in the request: `coach/rebuild.py` solves inside the GET/choice endpoint with a 5 s time limit; the market pool and xp are cached per projection run; on a time limit or error the last stored draft shows with "niet bijgewerkt" | a worker job per change; the page polls until the job is done |

Question D5:
D5 — Solve the rebuild inside the web request, or in the worker?
Project/branch/task: TopScout main, slice 8 weekly rebuild, T2.
ELI10: Today the weekly advice is computed in the background by the worker, and the page
just reads the result. The rebuild is different: each tap on Altijd / Nooit kiezen needs a
new best 18 right away, and the design promises no spinner. A rebuild solve took 0.05 to 0.4
seconds in the spike, so it can run inside the request itself. The worker route adds a queue
and polling for every tap.
Stakes if we pick wrong: taps feel slow (worker), or a slow solve blocks a web thread (request).
Recommendation: A because a sub-second solve fits a request, and a time limit plus the last
stored draft covers the slow case.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) In the request (recommended)
  ✅ A tap gets its new 18 in one round trip, as W8 promises, with no polling code
  ✅ The market pool is cached per projection run, so a tap only re-solves
  ❌ A slow solve holds one API thread for up to the 5 s time limit
B) Worker job per change
  ✅ The API never does solver work; the worker's queue already exists
  ❌ Each tap waits for the queue and needs polling; behind a news job it can take minutes
Net: A is simpler and fast enough; B protects the API from solver time at the cost of slow taps.
Header: Solve where
Options:
A) In the request (recommended)
`coach/rebuild.py` solves inside the endpoint (sync `def`, threadpool), `time_limit` 5 s;
the market pool and xp are cached per projection run id; the last good draft is stored on
`round_rebuild`, and on a time limit or error the page shows it with "niet bijgewerkt".
Tests: a timed-out solve returns the stored draft marked stale. Human ~4h / CC ~20 min.
B) Worker job per change
Each choice queues a `rebuild_team` job; the page polls until done. Human ~1d / CC ~45 min;
taps wait behind other jobs on the queue.

State: approved
Actual answer: A) In the request (owner, D5, 2026-12-11)
Accepted scope: `coach/rebuild.py` solves inside the endpoint (sync `def`), `time_limit` 5 s;
market pool and xp cached per projection run id; the last good draft stored on
`round_rebuild` and shown with "niet bijgewerkt" on a time limit or error. Test: a timed-out
solve returns the stored draft marked stale.
History: none

### R5: What a hand pick ("Zelf een ander kiezen") does in the solve
Finding: A3 (Section 1), P1, confidence 8/10, `engine/src/engine/draft.py:128-160`, in-host
Plan baseline: W20 "a link 'Zelf een ander kiezen' opens the other candidates for that spot,
each with its cost in points ('Bakker −5'); picking one sets him to Altijd kiezen (and lifts
an earlier Altijd kiezen in that same spot)"; "a hand pick is a lock (T2 returns the
candidates per spot)".
Runtime evidence: static read: the solver has no "spot": `solve(fixed=...)` fixes players to
0 or 1 and re-optimizes the whole 18 (draft.py:128-160). A lock on Bakker alone lets the
solver keep Godts and drop another forward instead. `replacement_patch` (decisions.py:42-95)
gives the exact value of one same-position swap without a MIP.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1–R4 | approved (D2–D5) | unchanged | unchanged |
| R5 hand-pick meaning | "a lock" (W20) | Altijd kiezen on the pick and Nooit kiezen on the player he replaces (both show in Jouw keuzes); the listed cost is an exact solve with both fixed | Altijd kiezen on the pick only, as W20 says; the listed cost is an exact solve with that lock; the panel then says who actually left, which may not be the tapped player |
| Candidate list | "candidates per spot" | top 5 same-position players by single-swap value (`replacement_patch`, no MIP), then 5 exact solves for the costs | same list and solves |

Question D6:
D6 — When you pick a replacement by hand, must the tapped player go?
Project/branch/task: TopScout main, slice 8 weekly rebuild, W20 and T2.
ELI10: You tap Godts, then "Zelf een ander kiezen", then Bakker. You mean "Bakker instead of
Godts". But the solver doesn't think in spots. If the pick is only "always pick Bakker" (W20's
wording), it may keep Godts and drop a different forward, Parrott say, because that's cheaper.
To make the swap literal, the pick must also put Godts on Nooit kiezen. Either way the listed
cost per candidate is an exact solve, so the number shown is the number you get.
Stakes if we pick wrong: you pick a replacement for Godts and Godts stays, or you get a block on
Godts you didn't explicitly set.
Recommendation: A because it does what the tap means; the extra Nooit kiezen is visible in Jouw
keuzes and removable.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Swap literally (recommended)
  ✅ "Bakker for Godts" is exactly what happens; the cost shown is that swap's exact cost
  ✅ Both choices show in Jouw keuzes, so it's clear why Godts is out next week too (W17)
  ❌ Adds a Nooit kiezen on Godts that carries over to next round until you remove it
B) Only lock the pick
  ✅ Matches W20's wording; one choice stored; the solver may find a cheaper way to fit Bakker
  ❌ Godts can stay while another player leaves, which reads as the app ignoring your tap
Net: A makes the tap literal at the cost of one extra visible block; B keeps W20's wording but can surprise.
Header: Hand pick
Options:
A) Swap literally (recommended)
A hand pick stores Altijd kiezen on the candidate and Nooit kiezen on the tapped player (and lifts
an earlier hand-pick lock for that tapped player). The list: top 5 same-position candidates by
single-swap value, each with an exact restricted solve (both fixed) for its cost. Tests: pick
Bakker for Godts gives Godts out, Bakker in, cost as listed. Human ~4h / CC ~20 min.
B) Only lock the pick
A hand pick stores Altijd kiezen on the candidate only; the cost is an exact solve with that
lock; the panel says who left ("Bakker erin, Parrott eruit"). Same list. Human ~3h / CC ~15 min.

State: approved
Actual answer: A) Swap literally (owner, D6, 2026-12-11)
Accepted scope: a hand pick stores Altijd kiezen on the candidate and Nooit kiezen on the tapped
player (lifting an earlier hand-pick lock for that tapped player); the list is the top 5
same-position candidates by single-swap value (`replacement_patch`), each costed by an exact
restricted solve with both fixed. Test: Bakker for Godts gives Godts out, Bakker in, cost as listed.
History: none

### R6: The rule behind each change's reason (W15) and how outs pair with ins
Finding: C1 (Section 2), P2, confidence 8/10, plan W15 and W5, in-host
Plan baseline: W15 "the reason, with the availability dot where news drove it ... or the gain
when it is just a better pick ... A change from your own choice says 'jouw keuze'"; W5 "one
row per change, paired within a position". No priority between reasons and no pairing rule.
Runtime evidence: the solver returns a squad, not pairs (draft.py:150-177); availability states
come from `calculator.unavailable` (calculator.py:76-87, out/doubtful), reusable as is. With two
or more changes in one position, which out pairs with which in is undefined, and the reason
("Pepi +12 verwacht") depends on that pairing. Net-cost-ascending order stays budget-legal for
any pairing (negative nets first raise money; every prefix of the positives sums to at most
their total, so the money left never drops below the final amount, which is ≥ 0).
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1–R5 | approved (D2–D6) | unchanged | unchanged |
| R6 pairing | "paired within a position" | per position, outs and ins each sorted by price (high first), paired in that order | per position, paired to maximise the shown gain of the first pairs (outs by xp low first, ins by xp high first) |
| R6 reason priority | unspecified | 1 out-player departed ("niet meer in de Eredivisie", R2); 2 out-player out or doubtful (dot + the availability text); 3 a choice of yours touches the pair ("jouw keuze"); 4 otherwise "<in> +N verwacht · thuis/uit tegen <club>" with N the whole-point xp gain of the pair | same priority |

Question D7:
D7 — How should outs pair with ins, so each change gets its reason?
Project/branch/task: TopScout main, slice 8 weekly rebuild, W15 and W5, T2.
ELI10: The solver hands back a new 18, not a list of swaps. With one change per position the
pairing is obvious. With two forwards out and two in, which out goes with which in decides the
reason line ("Pepi +12 verwacht") and each row's cost in the checklist. The order stays
budget-safe either way. Reasons then follow one priority: left the league, injured or doubtful,
your own choice, else the expected gain.
Stakes if we pick wrong: odd-looking pairs ("€ 1 mln sub out → € 5 mln star in, +14") or
reasons that don't match how you think about the swap.
Recommendation: A because price-matched pairs look like the swaps you'd type, and the money per
step stays small.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Pair by price (recommended)
  ✅ Dear out with dear in, cheap with cheap: rows read like real Scorito swaps
  ✅ Keeps each row's net cost small, so the "Over:" money moves in small steps
  ❌ A pair's gain can be small even when the position as a whole gains a lot
B) Pair by expected points
  ✅ The worst out pairs with the best in, so the first reason shows the biggest gain
  ❌ Pairs can mix a € 1 mln bench player with a € 5 mln star, which reads oddly
Net: both keep budget order safe; A reads like real swaps, B advertises the biggest gains.
Header: Pairing
Options:
A) Pair by price (recommended)
Per position, outs and ins each sorted by price (high first; ties by id) and paired in order.
Reason priority: departed, out/doubtful (with dot and text), "jouw keuze", else "+N verwacht ·
thuis/uit tegen <club>". Tests: two forwards out/in pair by price; each priority level shows
its text. Human ~3h / CC ~15 min.
B) Pair by expected points
Per position, outs sorted by xp low first, ins by xp high first, paired in order. Same reason
priority and tests. Human ~3h / CC ~15 min.

State: approved
Actual answer: A) Pair by price (owner, D7, 2026-12-11)
Accepted scope: per position, outs and ins each sorted by price (high first; ties by id),
paired in order. Reason priority: departed ("niet meer in de Eredivisie"), out/doubtful (dot +
availability text, via `calculator.unavailable`), "jouw keuze", else "<in> +N verwacht ·
thuis/uit tegen <club>". Tests: two forwards out/in pair by price; each priority level shows its text.
History: none

### R7: Regression contract for what must stay as it is
Finding: Section 3, CRITICAL (regression rule), confidence 9/10, `engine/src/engine/draft.py:68-70`
and `web/src/pages/Week.tsx`, in-host
Plan baseline: T1 "Tie-break prefers players already in the current squad, then id (W4)"; W16
"In the other rounds the squad is fixed and the section stays"; no regression contract named.
Runtime evidence: `DraftModel` is used by `round_draft`, `phase_draft`, `alternatives`,
`decision_cost` and `engine.tree` (draft.py:244-307, decisions.py:20, tree.py:27) and by the
backtest (`projections/backtest.py:35`); engine tests: `test_determinism.py` (7 tests),
`test_draft_properties.py` (5), the run365 golden. No UI test covers `Week.tsx` today
(web/src has news, captain, lineup tests, none for Week).
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1–R6 | approved (D2–D7) | unchanged | unchanged |
| R7 engine contract | none | with no owned set, every draft, cost, tree and backtest result is identical to today: engine suites and golden pass unmodified | same |
| R7 Deze week contract | none | outside rounds 18–22 `/api/week` keeps its fields and has no rebuild key; a new `week.ui.test.tsx` renders round 17 with "Nieuws over je spelers" and no rebuild, round 18 with the rebuild and without that section | API key test only; no new UI test |

Question D8:
D8 — How do we prove the rest of TopScout doesn't change?
Project/branch/task: TopScout main, slice 8 weekly rebuild, T1 and T4.
ELI10: Two existing things are at risk. The engine's tie-break (T1) is shared by the backtest,
the phase draft and the cost calculations; with no "owned" squad passed in, they must give
exactly today's answers. And Deze week outside the free rounds must look exactly as now,
news section included (W16). Intended changes: only rounds 18–22 get the rebuild. There is
no UI test for the week page today, so nothing would catch a broken round-17 page.
Stakes if we pick wrong: a quiet change in backtest results, or a broken Deze week in the
locked rounds nobody notices until round 23.
Recommendation: A because the week page has no test at all today, and one render test for
each mode is cheap.
Completeness: A=10/10, B=6/10
Pros / cons:
A) Engine + API + UI (recommended)
  ✅ Catches a broken round-17 page and a leaked rebuild key before deploy
  ✅ Engine golden and determinism suites unmodified prove the backtest is untouched
  ❌ A new vitest file with fixtures for two week payloads, about 100 lines [estimated]
B) Engine + API only
  ✅ Less test code; the API key test still catches a leaked rebuild in other rounds
  ❌ Nothing renders the page, so a broken layout in rounds 23–34 slips through
Net: A adds one small UI test file to cover a page that has none.
Header: Regression
Options:
A) Engine + API + UI (recommended)
Engine: `test_determinism.py`, `test_draft_properties.py` and the run365 golden pass unmodified
with no owned set. API: a `/api/week` test for round 17 asserts today's fields and no rebuild
key. UI: new `web/src/week.ui.test.tsx`: round 17 shows "Nieuws over je spelers" and no
rebuild; round 18 shows the rebuild and not that section. Human ~4h / CC ~20 min.
B) Engine + API only
The same engine and API assertions; no new UI test. Human ~2h / CC ~10 min.

State: approved
Actual answer: A) Engine + API + UI (owner, D8, 2026-12-11)
Accepted scope: engine `test_determinism.py`, `test_draft_properties.py` and the run365 golden
pass unmodified with no owned set; a `/api/week` round-17 test asserts today's fields and no
rebuild key; new `web/src/week.ui.test.tsx` renders round 17 (news section, no rebuild) and
round 18 (rebuild, no news section).
History: none

### R8: Per-player costs computed on tap, not all upfront
Finding: Section 4, P1, confidence 8/10, `engine/src/engine/decisions.py:114-122` and T2, in-host
Plan baseline: T2 returns "per-player cost in whole points, and the next candidates per spot
with their cost" with the draft.
Runtime evidence: `decision_cost` runs one restricted MIP solve per player when the decision
disagrees with the draft (decisions.py:114-122). Costs for all 18 shirts plus each searched
player: 18 solves of 0.05-0.4 s [measured: spike, plan line 22] = up to ~7 s [estimated] per
page load and per tap, above D5's 5 s limit. Hand-pick lists (D6) add 5 solves each.
Comparison grid:

| Choice | Current | A | B |
|---|---|---|---|
| R1–R7 | approved (D2–D8) | unchanged | unchanged |
| R8 cost timing | all costs in the draft response | the draft response holds the 18 and the changes only; tapping a shirt (or a search result) calls a cost endpoint: one `decision_cost` solve (≤ 0.4 s); "Zelf een ander kiezen" calls a candidates endpoint (5 solves, ≤ 2 s [estimated]); results cached per (run, choices) | all 18 costs computed with every draft response |

Question D9:
D9 — Compute "what does this player cost" when you tap him, or for all 18 at once?
Project/branch/task: TopScout main, slice 8 weekly rebuild, T2 performance.
ELI10: Each cost line ("Zonder Pepi: 6 punten minder") is one extra solve. The plan returns
the cost of every shirt with the draft: 18 solves, up to about 7 seconds, on every page load
and every tap. Most shirts are never tapped. Computing the cost when you tap a shirt takes
one solve, well under a second, and the panel opens at the same moment anyway.
Stakes if we pick wrong: a page that takes seconds per tap and hits the 5 s limit (D5).
Recommendation: A because the panel only needs the tapped player's cost, and one solve fits easily.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Cost on tap (recommended)
  ✅ Page and taps stay well under a second: one solve each, not eighteen
  ✅ Cached per projection run and choices, so tapping the same shirt again is instant
  ❌ Two small extra endpoints (cost, candidates) and a short wait inside the panel
B) All costs upfront
  ✅ One response has everything; the panel opens with no second request
  ❌ Up to ~7 s per load and per tap, over the 5 s limit agreed in D5
Net: A keeps every tap fast for two small endpoints; B is one call but too slow.
Header: Cost timing
Options:
A) Cost on tap (recommended)
The draft response holds the 18 and the changes. `GET .../rebuild/cost?player=` runs one
`decision_cost` (exact) for the tapped or searched player; `GET .../rebuild/candidates?player=`
returns D6's top 5 with exact costs. Both cached per (run, choices). Tests: cost matches a
fresh solve; cache hit on repeat. Human ~4h / CC ~20 min.
B) All costs upfront
The draft response carries all 18 costs (18 solves). Human ~2h / CC ~10 min; up to ~7 s per
request [estimated].

State: approved
Actual answer: A) Cost on tap (owner, D9, 2026-12-11)
Accepted scope: the draft response holds the 18 and the changes; `GET .../rebuild/cost?player=`
runs one exact `decision_cost`; `GET .../rebuild/candidates?player=` returns D6's top 5 with
exact costs; both cached per (run, choices). Tests: cost matches a fresh solve; cache hit on repeat.
History: none

### Section 4, Performance

1. [P1] (confidence: 8/10) `engine/src/engine/decisions.py:114-122` (in-host): all 18 costs
   upfront would be up to ~7 s per request [estimated] (R8).
2. No N+1: the pool is built once per projection run (`squad_pool`, teams.py:173-196) and
   cached (R4); the base roster and choices are one query each. Memory: one pool per run,
   about 400 players × 1 round [estimated], small. No issues.
Dispositions: 1 accepted (D9, A).

### Outside voice (Codex, 2026-12-11)

Codex completed (gpt-6-astra, plan-review); five findings, each verified below and taken
through its own question: O1 ticks after a new proposal (R9), O2 adopt vs an entered lineup
(R10), O3 concurrency (R11), O4 an unaffordable starting squad (R12), O5 hidden news for kept
players (R13).

### R9: The checklist after some changes are done and a new proposal is used
Finding: O1, High, confidence 8/10, plan W9 ("ticks on changes that are still in it stay
ticked"), reviewer Codex, confirmed in-host
Plan baseline: W9 and W5 as written; D4 freezes the base at the last deadline.
Runtime evidence: logic, no code yet: with base A and A→B ticked (done in Scorito), a new best
18 containing A→C lists "A→C" although A is gone; a new best 18 keeping A drops the row, so
nothing tells you to bring A back while B sits in Scorito.
Comparison grid:

| Choice | Current | A Apply | B Keep | C Investigate | D Defer |
|---|---|---|---|---|---|
| R9 checklist steps | changes vs the frozen base; ticks kept where the change still exists | the summary and pitch still compare to the frozen base (D4); the checklist steps are computed from the "done" squad = base + ticked changes, so A→B done then A→C gives "B→C", and back to A gives "B→A" | as now | look at real cases first, no change | leave as is for now |
| R1–R8 | approved | unchanged | unchanged | unchanged | unchanged |

Question D10:
D10 — After you've done some changes, should the checklist count from what you've already done?
Project/branch/task: TopScout main, slice 8 weekly rebuild, W5/W9, T3 and T5 (outside voice O1).
ELI10: You tick "Hato → Dest" and do it in Scorito. On Thursday news makes the best 18 "Hato →
Brouwer" instead, and you tap Gebruiken. Counted from last round's 18, the list says "Hato →
Brouwer", but Hato is already gone; you need "Dest → Brouwer". If the new best 18 keeps Hato,
the row vanishes and nothing tells you to bring Hato back. Counting the steps from "last
round's 18 plus what you ticked" fixes both, while the summary still compares to last round.
Stakes if we pick wrong: after a Thursday update the checklist tells you to sell a player you no
longer have, or silently leaves a wrong player in your Scorito team.
Recommendation: A because ticks are exactly the record of what's done in Scorito; counting from
them is the only way the steps stay doable.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: count from done
  ✅ Every step is doable in Scorito, also after a Thursday update (W9)
  ✅ Uses the ticks already stored (W5); no new data, D4's frozen base stays for the summary
  ❌ A wrong tick (ticked but not done) now leads the next steps astray too
B) Keep: as written
  ✅ No extra rule; the list always compares to last round's 18
  ❌ After a new proposal the list can name a player you already sold
C) Investigate first
  ✅ Checks how often a proposal changes after ticks before building anything
  ❌ Round 18's window is short; there is no data until the rebuild is live
D) Defer
  ✅ Ships the plan as is and fixes it once it happens in practice
  ❌ The first time it happens is a live round with a wrong checklist
Net: A makes the checklist follow what you actually did; the rest leave a known wrong list.
Header: Done steps
Options:
A) Apply: count from done
Checklist steps = diff between the new best 18 and the done squad (frozen base + ticked
changes); done ticks stay as the record of what's done and show as "gedaan"; the summary and
pitch compare to the frozen base (D4).
Tests: A→B ticked then a proposal with A→C gives one step "B→C"; a proposal back to A gives
"B→A". Human ~4h / CC ~20 min.
B) Keep: as written
Steps compare to the frozen base; ticks kept where the same change exists. No work.
C) Investigate first
No change now; look at real round-18 cases after launch, then decide. R9 stays pending.
D) Defer
No change now; a TODO to revisit after round 18. R9 stays pending.

State: approved
Actual answer: A) Apply: count from done (owner, D10, 2026-12-11)
Accepted scope: checklist steps = diff between the best 18 and the done squad (frozen base +
ticked changes); done ticks stay and show as "gedaan"; summary and pitch compare to the frozen
base (D4). Tests: A→B ticked then a proposal with A→C gives "B→C"; back to A gives "B→A".
History: none

### R10: Adopting must also replace a lineup you entered by hand for that round
Finding: O2, High, confidence 8/10, `topscout/src/topscout/coach/round_selection.py:133-146` and
`topscout/src/topscout/notify/captain.py:55-61`, reviewer Codex, confirmed in-host
Plan baseline: W6 "makes the draft your squad for the round at once (a `team_roster` version
with source `draft_commit`; Deze week, the captain alert and the injury alerts follow".
Runtime evidence: static read: `commit_roster` only queues advice; `advised()` sets
`recommendation_id` on the round's selection and nothing else (round_selection.py:133-146);
the captain alert takes the user's own captain when it counts, "an entry by hand"
(captain.py:55-61). A lineup entered by hand for round 18 before adopting keeps its players and
captain after "Alles overnemen", so the alert can follow a player you're selling.
Comparison grid:

| Choice | Current | A Apply | B Keep | C Investigate | D Defer |
|---|---|---|---|---|---|
| R10 adopt vs entered lineup | adopt writes the roster only | adopt also clears the round's hand-entered lineup (players and captain) when it holds a player not in the new 18, and says so ("Je opstelling voor ronde 18 is gewist: je team is veranderd"); a lineup with only kept players stays | as now | check with a test first, no change | leave for now |
| R1–R9 | approved | unchanged | unchanged | unchanged | unchanged |

Question D11:
D11 — Should "Alles overnemen" clear a lineup you already entered for that round?
Project/branch/task: TopScout main, slice 8 weekly rebuild, W6, T3 (outside voice O2).
ELI10: If you entered your round-18 lineup by hand (the lineup editor) and then adopt the
rebuild, TopScout only swaps your squad. The entered lineup, captain included, stays. The
captain alert trusts an entered captain over the advice, so it could keep watching a player
you're about to sell. Clearing the entered lineup when it holds sold players makes the alerts
follow the new advice, and the page says what happened.
Stakes if we pick wrong: a captain alert about a player who is no longer in your team.
Recommendation: A because the entered lineup no longer matches your squad, and a stale captain
alert is the one thing W6 promised to avoid.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: clear it
  ✅ Alerts and Deze week follow the adopted 18, as W6 promises
  ✅ Only when the entered lineup holds a sold player; a still-valid one stays
  ❌ You re-enter your lineup if you had one; the page tells you so
B) Keep: as written
  ✅ No code; an entered lineup is never touched by TopScout
  ❌ The captain alert can follow a sold player after adopting
C) Investigate first
  ✅ A test can confirm the exact alert behavior before changing anything
  ❌ The code read already shows the path; a test only repeats it
D) Defer
  ✅ Rare until people enter lineups before adopting
  ❌ Leaves a known wrong alert in the first free round
Net: A makes adopting complete at the cost of re-entering a lineup that's become wrong.
Header: Lineup
Options:
A) Apply: clear it
On adopt, if the round's selection has a hand-entered lineup containing a player not in the new
18, clear its players and captain (keep the prediction) and show "Je opstelling voor ronde 18
is gewist: je team is veranderd." Tests: adopt with a sold captain entered clears it and the
alert uses the advice; adopt with only kept players leaves it. Human ~3h / CC ~15 min.
B) Keep: as written
Adopt writes the roster only. No work.
C) Investigate first
Write a test reproducing the stale captain first, then decide. R10 stays pending.
D) Defer
No change now; a TODO. R10 stays pending.

State: approved
Actual answer: A) Apply: clear it (owner, D11, 2026-12-11)
Accepted scope: on adopt, a hand-entered lineup for that round that holds a player not in the
new 18 loses its players and captain (prediction kept), with "Je opstelling voor ronde 18 is
gewist: je team is veranderd." Tests: a sold captain entered is cleared and the alert uses the
advice; a lineup with only kept players stays.
History: none

### R11: Stale writes from a second phone or an out-of-order solve
Finding: O3, High (Codex) / P2 in-host, confidence 6/10, plan T3 ("Draft record per user and
round: version, choices, ticks"), reviewer Codex, partly confirmed in-host
Plan baseline: T3 names a "version" without saying what it guards; D5 solves in the request.
Runtime evidence: no code yet. Two devices (phone in Scorito, laptop) can both send choices or
ticks; with request-time solves (D5) a slower earlier response can arrive after a later one.
Nothing in the plan rejects a write based on an older state, or an adopt after the deadline.
Medium confidence: verify the real risk is two devices, since one user rarely taps on both.
Comparison grid:

| Choice | Current | A Apply | B Keep | C Investigate | D Defer |
|---|---|---|---|---|---|
| R11 stale writes | unspecified | `round_rebuild.revision` (int) goes up on every change to choices, ticks or the draft; each write sends the revision it saw; an older one gets 409 and the page reloads with "Bijgewerkt op een ander apparaat"; adopt adopts exactly the revision shown | last write wins | measure first, no change | leave for now |
| Adopt after the deadline | refused in every column: W13 moves the page to the next round at the deadline, so refusing a late adopt (rechecked after the solve) is required proof of W13, carried into T3 | same | same | same | same |
| R1–R10 | approved | unchanged | unchanged | unchanged | unchanged |

Question D12:
D12 — Guard against a second phone or a slow answer overwriting newer choices?
Project/branch/task: TopScout main, slice 8 weekly rebuild, T3 (outside voice O3).
ELI10: You may have TopScout open on your phone and your laptop, and each tap now waits for a
solve. If an older screen sends a choice or a tick, it can overwrite what you just did on the
other device, and "Alles overnemen" could adopt a draft you no longer see. A revision number
on the rebuild fixes this: each write says which version it saw, and an outdated one is refused
and the page reloads. (A late adopt after the deadline is refused in any case: W13.)
Stakes if we pick wrong: a lost tick or choice, or an adopted 18 that isn't the one on screen.
Recommendation: A because the check is one integer column and one comparison per write.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: revision check
  ✅ An outdated screen can't overwrite newer ticks or choices; you see a reload instead
  ✅ "Alles overnemen" adopts exactly the draft on screen, not a newer one
  ❌ A reload message now and then when two devices are both open
B) Keep: last write wins
  ✅ No extra field or 409 handling in the web client
  ❌ Two open devices can silently undo each other's ticks
C) Investigate first
  ✅ Shows whether anyone actually uses two devices during a rebuild
  ❌ No usage data exists before round 18
D) Defer
  ✅ Ship sooner; add the check if a lost tick is ever reported
  ❌ A lost tick may never be reported; you'd just redo work in Scorito
Net: A costs one column and a reload message; B risks silent lost work.
Header: Stale writes
Options:
A) Apply: revision check
`round_rebuild.revision` increases on every change; writes send the revision they saw; a stale
one gets 409 and the page reloads ("Bijgewerkt op een ander apparaat"); adopt carries the
revision shown. Tests: a stale tick gets 409; a stale adopt gets 409. Human ~3h / CC ~15 min.
B) Keep: last write wins
No revision; the last write wins. No work.
C) Investigate first
Log how often one user writes from two devices in round 18, then decide. R11 stays pending.
D) Defer
No change now; a TODO. R11 stays pending.

State: approved
Actual answer: A) Apply: revision check (owner, D12, 2026-12-11)
Accepted scope: `round_rebuild.revision` increases on every change; writes send the revision they
saw; a stale one gets 409 and the page reloads ("Bijgewerkt op een ander apparaat"); adopt
carries the revision shown. Tests: a stale tick gets 409; a stale adopt gets 409. Also (W13,
required proof): an adopt after the round's deadline is refused, rechecked after the solve.
History: an earlier draft of D12 bundled the deadline refusal into option A; split out before
asking because W13 already requires it.

### R12: A starting squad that is over the new budget
Finding: O4, Medium, confidence 7/10, `topscout/src/topscout/coach/selection.py:18-20`, reviewer
Codex, confirmed in-host
Plan baseline: W13 "the checklist (W5) orders its rows so the money left never drops below zero";
R6's proof assumes the start is affordable.
Runtime evidence: static read: the picker accepts any 18 ("Budget and the club limit are not
checked: prices and clubs move after a squad is locked in", selection.py:18-20); winter prices
reprice the base 18. If the base costs more than € 50 mln at the new prices, the money left
starts below zero and no order keeps every step legal. Scorito's own rule for a team that is
over the new budget is unknown (not checked; the window opens around 2026-12-18).
Comparison grid:

| Choice | Current | A Apply | B Keep | C Investigate | D Defer |
|---|---|---|---|---|---|
| R12 over-budget start | unhandled | when the base is over the budget at the new prices, the checklist opens with an amber line ("Je team kost € 51,2 mln: € 1,2 mln boven het budget. Doe eerst de wissels die geld opleveren.") and keeps the ascending order | as now | the owner checks in Scorito once the window opens (~2026-12-18): with a team over the new budget, does Scorito allow a change that lowers the total but stays over? Then a follow-up decision; nothing built now | leave for now |
| R1–R11 | approved | unchanged | unchanged | unchanged | unchanged |

Question D13:
D13 — What should the checklist do when your squad is over the new budget at winter prices?
Project/branch/task: TopScout main, slice 8 weekly rebuild, W13, T5 (outside voice O4).
ELI10: The checklist promises your money never drops below zero while you type the changes.
That only holds if your current 18 fits the € 50 mln budget at the new winter prices. If prices
rose and your 18 now costs € 51 mln, you start below zero, and whether Scorito even lets you make
a change while over budget is unknown. The window opens around 18 December, three weeks before
round 18's deadline, so you can check in Scorito itself.
Stakes if we pick wrong: a checklist step that Scorito refuses, with no explanation on the page.
Recommendation: C because Scorito's rule decides the right fix, and it can be checked on about
18 December, well before the 8 January deadline.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: amber warning
  ✅ You are told up front that you start over budget and what to do first
  ✅ Small: one check of the base cost against the budget, one amber line
  ❌ Built without knowing Scorito's rule; the advice text may be wrong
B) Keep: as written
  ✅ No work; most squads fit after repricing anyway
  ❌ An over-budget start gives steps Scorito refuses, without a word
C) Investigate first
  ✅ One check in Scorito (~18 Dec) settles the rule before anything is built
  ❌ Needs you in Scorito with an over-budget team, or a friend's team that is
D) Defer
  ✅ Nothing now; deal with it if it ever happens
  ❌ It can happen in round 18 itself, the first rebuild
Net: C learns Scorito's rule first; A warns blindly; B and D leave a silent failure.
Header: Over budget
Options:
A) Apply: amber warning
When the base costs more than the budget at the new prices, the checklist opens with an amber
line naming the excess and "Doe eerst de wissels die geld opleveren"; the order stays ascending
by net cost. Test: a base € 1,2 mln over shows the line. Human ~2h / CC ~10 min.
B) Keep: as written
No check. No work.
C) Investigate first
Bounded: the owner checks in Scorito once the window opens (~2026-12-18) whether a change that
lowers an over-budget total is allowed; nothing is built now; R12 stays pending until then.
D) Defer
No change now; a TODO. R12 stays pending.

Question D14 (reopened after the owner's answer to D13):
D14 — Which players does Scorito drop at the winter repricing?
Project/branch/task: TopScout main, slice 8 weekly rebuild, D4 base 18, T2 and T5 (outside voice O4).
ELI10: You said Scorito drops a player automatically when his price rises. So your team can't
start over budget, but the frozen base from D4 (your 18 at round 17's deadline) would still list
that player, and the checklist would tell you to sell someone Scorito already removed. TopScout
can work out who was dropped from the price lists, if the rule is simply "every player whose
price went up". If Scorito only drops some of them, TopScout has to wait for a sync or
screenshot of your team after the window opens.
Stakes if we pick wrong: a checklist that starts with "sell X" for a player who is already gone,
and money left that is off by his price.
Recommendation: A if that's how Scorito works, because TopScout can then do it alone from prices.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Every risen player is dropped
  ✅ TopScout knows the dropped players from the price lists alone, no sync needed
  ✅ Their places show as "koop" rows; the money left starts from the players you keep
  ❌ Wrong if Scorito keeps some risen players (e.g. only drops until the team fits)
B) Only some are dropped
  ✅ Works whatever Scorito's exact rule is: your synced team after the window is the truth
  ❌ The rebuild can't show your changes until you sync or upload screenshots after ~18 Dec
Net: A works from prices alone if the rule is "every risen player"; B waits for your team.
Header: Dropped
Options:
A) Every risen player is dropped
The base 18 (D4) minus every player whose winter price is higher than his price at round 17's
deadline; those places become "koop" rows; the money left starts at the budget minus the kept
players' new prices. Test: a base with one risen player gives a "koop" row and the right money.
Human ~3h / CC ~15 min.
B) Only some are dropped
Before a sync or screenshot import after the winter prices arrive, the rebuild shows the info
banner "Werk je team bij na de nieuwe prijzen" and no checklist; after it, that roster is the
base. Test: before the sync, the banner; after it, the checklist. Human ~3h / CC ~15 min.

State: approved
Actual answer: D13 answered with a fact, not an option: "Scorito will drop the player
automatically if the price rises." (owner, 2026-12-11). An over-budget start therefore can't
happen. D14: A) Every risen player is dropped (owner, 2026-12-11).
Accepted scope: the base 18 (D4) minus every player whose winter price is higher than his price
at round 17's deadline; those places become "koop" rows (reason "Prijs gestegen: door Scorito
uit je team gehaald"); the money left starts at the budget minus the kept players' new prices.
Test: a base with one risen player gives a "koop" row and the right money. The ascending
checklist order (R6) then holds, since the start is affordable.
History: D13 options A–D as above; none chosen; D14 asked after the owner's fact.

### R13: Kept players who are injured lose their news in rounds 18–22
Finding: O5, Medium, confidence 7/10, plan W16, reviewer Codex, confirmed in-host
Plan baseline: W16 hides "Nieuws over je spelers" in rounds 18–22 because the rebuild's reasons
carry the news for players it sells.
Runtime evidence: plan logic: a player on Altijd kiezen (W7, carried by W17), or kept because
selling him costs more, stays in the 18, so no change row and no reason carries his injury.
Until "Alles overnemen" nothing in Scorito changes either.
Comparison grid:

| Choice | Current | A Apply | B Keep | C Investigate | D Defer |
|---|---|---|---|---|---|
| R13 news for kept players | hidden in rounds 18–22 | the news section stays hidden; a kept player who is out or doubtful (`calculator.unavailable`) gets the red/amber dot on his shirt and his news line at the top of his panel; Altijd kiezen on an out player adds "Hij is geblesseerd" to the cost line | as written | look at round 18 first | leave for now |
| R1–R12 | approved | unchanged | unchanged | unchanged | unchanged |

Question D15:
D15 — How does an injured player you keep still get noticed in rounds 18–22?
Project/branch/task: TopScout main, slice 8 weekly rebuild, W16, T4 (outside voice O5).
ELI10: In the free rounds the "Nieuws over je spelers" section is hidden, because the rebuild
explains every sale with its reason. But a player you put on Altijd kiezen, or one the rebuild
keeps anyway, has no change row, so his injury shows nowhere. A small red or amber dot on his
shirt and the news line at the top of his panel fixes that without bringing the section back.
Stakes if we pick wrong: you keep an injured player through the free rounds without seeing why
he's a risk.
Recommendation: A because the pitch already has the dot style for out and doubtful, and it puts
the news where you look at that player.
Note: options differ in kind, not coverage — no completeness score.
Pros / cons:
A) Apply: dot + panel line
  ✅ An injured kept player is visible on the pitch at a glance, no extra section
  ✅ Reuses `calculator.unavailable` and the pitch's existing out/doubtful dot
  ❌ A second place shows injury news, next to the change reasons
B) Keep: as written
  ✅ No extra UI; the page stays as the owner approved it in W16
  ❌ A locked or kept injured player shows no news at all in rounds 18–22
C) Investigate first
  ✅ Shows how often a kept player is injured in round 18 before adding UI
  ❌ Round 18 is the first free round; the gap shows only once it happens
D) Defer
  ✅ Ships W16 as designed; the dot can follow later
  ❌ Five free rounds pass with the gap
Net: A shows the injury on the shirt you keep; the rest leave it invisible.
Header: Kept news
Options:
A) Apply: dot + panel line
Kept players that `calculator.unavailable` marks out or doubtful get the pitch's red/amber dot
and their news line at the top of the player panel; Altijd kiezen on an out player adds
"Hij is geblesseerd". Tests: a locked out player shows the dot and the line. Human ~2h / CC ~10 min.
B) Keep: as written
No dot or line for kept players. No work.
C) Investigate first
Count injured kept players in round 18, then decide. R13 stays pending.
D) Defer
No change now; a TODO. R13 stays pending.

State: approved
Actual answer: A) Apply: dot + panel line (owner, D15, 2026-12-12)
Accepted scope: kept players that `calculator.unavailable` marks out or doubtful get the pitch's
red/amber dot and their news line at the top of the player panel; Altijd kiezen on an out player
adds "Hij is geblesseerd". The news section stays hidden in rounds 18–22 (W16). Test: a locked
out player shows the dot and the line.
History: none

Approval readiness: PASS. Checked R1 (D2 A), R2 (D3 A), R3 (D4 B), R4 (D5 A), R5 (D6 A),
R6 (D7 A), R7 (D8 A, regression contract), R8 (D9 A), R9 (D10 A), R10 (D11 A), R11 (D12 A;
late-adopt refusal is W13's required proof), R12 (owner fact on D13 + D14 A), R13 (D15 A). Each
cites the owner's own answer; Scope Challenge finding 3 and Code quality finding 2 implement
approved W17/W8 behavior. No deferrals.

## Eng review outputs (2026-12-11/12)

### NOT in scope (eng review)

- Phase mode (rounds 23–34): unchanged, still its own review (TODO from the design review).
- Background (worker) solves for the rebuild: D5 chose the request; revisit only if the 5 s
  limit is hit in practice.
- Reading the user's team from Scorito after the winter repricing: D14 derives the dropped
  players from prices, so no sync is required.
- Merging hand-entered lineups into the adopted 18: D11 clears an outdated one instead.

### What already exists (eng review)

- `engine.draft.round_draft` / `DraftModel` with locks and excludes: extended, not rebuilt
  (T1 changes only the tie-break rank and `_canonical`'s twin rule; R1).
- `engine.decisions.decision_cost`: reused as is for each tap's cost (R8).
- `coach/teams.py` `squad_pool`, `commit_roster`, `current_roster`: reused; the rebuild adds
  the departed-player exclude (R2) and a frozen base (R3) on top.
- `coach/calculator.py` `unavailable`: reused for reasons and kept-player dots (R6, R13);
  `rule_breaks` deliberately not reused (Code quality 2).
- `coach/round_selection.py` `advised`, and the captain alert's `counts_for_captain`: reused;
  adopt adds the clear of an outdated hand-entered lineup (R10).
- `/team/golden-subs/candidates` and `/search` (api/coach.py:978, 989): the pattern for the
  rebuild's cost and candidates endpoints; `GET /api/players` (api/coach.py:728) backs the
  player search (W20).

### Failure modes

| Path | Realistic failure | Test | Handling | User sees |
|---|---|---|---|---|
| Solve in the request | over 5 s on a busy box | T2 timeout test | stored draft, "niet bijgewerkt" (R4) | clear |
| Locks that can't all hold | infeasible solve | T2 broken-rule test | names club/position/budget and the players (W8) | clear |
| Carried choice on a departed player | `DraftProblem` ValueError | T2 test (finding 3) | dropped with a note (W17) | clear |
| Winter repricing | base still lists a player Scorito dropped | T2 risen-player test | "koop" row (R12, D14) | clear; rests on the owner's rule (unverified premise) |
| Thursday re-solve after ticks | checklist names a sold player | T3 A→B/A→C test | steps from the done squad (R9) | clear |
| Two devices | older screen overwrites ticks | T3 409 test | revision check, reload (R11) | clear |
| Adopt after the deadline | squad written for a locked round | T3 late-adopt test | refused (W13) | clear |
| Adopt with a lineup entered | captain alert follows a sold player | T3 + captain alert test | lineup cleared with a message (R10) | clear |
| Cost on tap | solve fails or is slow | T2 cache/timeout tests | R4 fallback, cost line says it can't be computed | clear |
| Kept injured player | no change row, no news | T4 dot test | dot + panel line (R13) | clear |
| Other rounds | rebuild leaks into round 17 or 23+ | R7 API + UI tests | n/a | caught before deploy |

Critical gaps: 0. Every path has a planned test and a visible outcome.

### Worktree parallelization strategy

| Step | Modules touched | Depends on |
|------|----------------|------------|
| T1 owned-first tie-break | engine/ | — |
| T3 rebuild record, revision, adopt | topscout/migrations, topscout/core, topscout/coach | — |
| T2 rebuild solve, reasons, cost endpoints | topscout/coach, topscout/api | T1 (owned arg), T3 (table) |
| T4–T7 web | web/src | T2's response types (fixtures first) |

Lane A: T1 (engine/). Lane B: T3 → T2 (topscout/). Lane C: T4 → T5 → T6 → T7 (web/), built
against fixture payloads agreed from T2's types.
Execution order: launch A + B + C; merge A before B wires the owned set into the solve; C
switches from fixtures to the live API once B lands. One branch, one PR (no ship policy).
Conflict flags: none across lanes; T2 and T3 share `topscout/coach` and stay sequential in B.

### Reality rows

REALITY: premise-table finding 9 premises, 7 verified with receipts, 2 unverified (Scorito drops every risen player: owner's statement, no receipt; window opens ~2026-12-18: estimate) topscout/src/topscout/coach/round_selection.py:133
REALITY: already-done pass `git log origin/main --since=2026-12-09` on draft.py, decisions.py, teams.py, round_selection.py, api/coach.py, Week.tsx, captain.py and `--grep rebuild/_canonical`: no hits docs/designs/weekly-draft.md:273
REALITY: surface-check pass `/api/week` (api/coach.py:487), `/api/players` (728), `/team/golden-subs/candidates` (978) exist; rebuild routes are new by design topscout/src/topscout/api/coach.py:487
REALITY: binding-decisions pass `gstack-decision-search --scope branch --recent 50` lists only slice-7 news decisions; none overruled here; the plan has no Binding decisions section docs/designs/weekly-draft.md:60
REALITY: numbers pass solve 0.05-0.4 s [measured: spike] docs/designs/weekly-draft.md:22
REALITY: numbers pass request limit 5 s [decided: D5] docs/designs/weekly-draft.md:671
REALITY: numbers pass 18 solves ~7 s [estimated] and pool ~400 players [estimated], one decision_cost solve each engine/src/engine/decisions.py:114
REALITY: deferred-asks pass no linked issue; every owner ask (W1–W21, the 2026-12-11 rework messages) is in scope, none left out docs/designs/weekly-draft.md:141
REALITY: pr-count pass no `.gstack/ship-policy.json`; default one PR docs/designs/weekly-draft.md:273

### Unresolved decisions

None. All 15 questions of this review (D1–D15) have the owner's answer.

### Completion summary

- Step 0: Scope Challenge — scope accepted as-is (smaller arrangement, D1)
- Reality rows: 7/7 applicable rows emitted, 2 unverified premises
- Architecture Review: 3 issues found
- Code Quality Review: 2 issues found
- Test Review: diagram produced, 21 gaps identified
- Performance Review: 1 issue found
- NOT in scope: written
- What already exists: written
- TODOS.md updates: 0 items proposed to user
- Failure modes: 0 critical gaps flagged
- Unresolved decisions: 0 in this review
- Outside voice: codex (gpt-6-astra), completed, 5 findings, all accepted (D10–D15)
- Parallelization: 3 lanes, 3 parallel / 0 sequential (T3 → T2 sequential inside lane B)
- Lake Score: 3/3 = answers picking a 10/10 option / answers scored for Completeness

### Suppressed findings

- (confidence 5/10) T1's new owned-first rank could change which of two equal options wins
  wherever DraftModel's tie-break term reaches (draft.py:68-70); only the squad term was read.
  With no owned set the rank is today's, and R7's determinism and golden suites would catch a
  change. Kept out of the main list.

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 0 | – | – |
| Outside Review | codex (gpt-6-astra) via `/plan-eng-review`, 2026-12-11 | Independent 2nd opinion | 3 | completed, issues_found | 5 findings (3 High, 2 Medium), all accepted: R9–R13 (D10–D15) |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 3 | ISSUES OPEN (all mapped to tasks) | 27 issues, 0 critical gaps |
| Design Review | `/plan-design-review` | UI/UX gaps | 1 for this plan | CLEAR | score: 1/10 → 8/10, 13 decisions; owner rework W14–W21 (2026-12-11) |
| DX Review | `/plan-devex-review` | Developer experience gaps | 0 | – | – |

- **OUTSIDE COVERAGE:** codex, eng plan-review phase, completed 2026-12-11, 5 issues found (checklist after ticks, adopt vs entered lineup, stale writes, winter repricing, kept-player news); each verified in code or plan and answered by the owner. Design phase: codex and in-host both completed 2026-12-09.
- **CROSS-MODEL:** no native outside reviewer ran in the eng phase, so there is no overlap analysis; codex's findings were checked in-host (captain path at round_selection.py:133-146 and notify/captain.py:55-61; picker budget at coach/selection.py:18-20).
- **VERDICT:** DESIGN CLEARED. Eng review complete with every finding decided and mapped to T1–T7 (status issues_open means mapped work, not open questions); ready to implement. Two premises rest on the owner's word: Scorito drops every risen player, and the transfer window opens around 2026-12-18.

NO UNRESOLVED DECISIONS
