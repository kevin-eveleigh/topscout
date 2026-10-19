# The web app (slice 5): design spec

Settled in `/plan-design-review` on 2026-09-24 with the owner. Wireframes:
`~/.gstack/projects/kevin-eveleigh-topscout/designs/this-week-20260924/board-v3.html`.

## Principles

- **Dutch** throughout (web, email, Telegram). The owner's ops alerts stay English.
- **Squad, not lineup.** TopScout knows your 18 and advises your lineup. It does not track
  what you fielded: Scorito gets nothing back, and nobody syncs every round (owner,
  2026-09-24). So there is no "I used the advice" button and no swap advice relative to
  your lineup; only facts about your players. The lineup sync still works and is kept
  when someone sends one, but nothing depends on it.
  One exception (owner, 2026-10-17): the golden-sub calculator's **"Ik heb dit gedaan"**
  records golden subs made in Scorito, a squad change, not a lineup.
- **Phone first**, 375 px wide, one column, 44 px touch targets. On a laptop the same
  column is centred, max 34 rem.
- **Rules come from `/api/ruleset`**; the web never hard-codes a squad shape or formation.

## Tokens

Carried over from the landing page: system font stack, `--bg #f6f7f4`, `--fg #1b1f1a`,
`--muted #5d665b`, `--line #dfe3dc`, `--accent #1f7a3a`, amber `#9a6a00` on `#fbf0d6`
(doubtful), red `#b3261e` on `#fbe4e2` (out). Dark mode: the landing page's dark palette.
Numbers use tabular figures and a decimal comma (`8,4`). Times are Europe/Amsterdam.

## Navigation

Two tabs at the bottom: **Deze week** and **Instellingen**. Sign-in, join, `/sync`, the
squad picker and the golden-sub calculator are full-screen flows outside the tabs.

## Deze week (home)

Top to bottom (owner's order):
1. **Speelronde N**, the deadline (`vr 9 okt 20:00`) and a live countdown. A moved
   deadline shows "verschoven, was …".
2. **Nieuws over je spelers**: one line per player who is out or doubtful, or changed in
   the last 7 days (red dot for out, amber for doubtful, green for fit again), with the
   reason, expected return and when it changed. Hidden when there is nothing.
3. **Advies** on a pitch (owner, 2026-09-24: "more in the direction of Scorito", not a
   copy): the XI in formation, forwards at the top, each player as a shirt in his club's
   colours with his surname and xp, a C badge for the captain and a red or amber dot
   when something matters (out, doubtful, bench expected, not on the market). The
   formation (e.g. 3-4-3) sits above the pitch. Bench (telt 50%) and tribune follow as
   smaller shirts on a dark strip. **Tap a player** for the detail under the pitch
   (variant B, owner 2026-09-25): a bar of start / invaller / speelt niet, the points in
   each case, "meestal tussen X en Y" (the model's own 10th-90th percentile, floored at
   0), the match against his normal match, and the captain's double. **"Hoe is dit
   berekend?"** opens the tables behind every number, read back from the run's stored
   explanation (`components.why`, coach/explain.py): his recent club matches with their
   weights, last season, the price estimate and the formula for the start chance, then
   (since 2026-09-26) the fitted situation factors ("situatie": last match started, came
   on, missing lately, the match back, position and price) that turn v1's chance into
   the one the xp uses; per
   point type his own average, the estimate, the blend, the match factor and the result,
   for a start and for a sub appearance; and the final sum. Only point types that count
   for his position appear.
4. **Kapitein en voorspelling**: captain (x2 or x3), expected total, and the match of
   the week with the pick (no points blurb).
   **Gouden wissels** (locked stretch only): the golden subs left and up to three plans,
   best first (since 2026-10-06; before, only the best), each with its swaps and the
   points it gains over keeping the +250 bonus per unused sub. Plans are for the next
   round: a golden sub is always made for the coming round (owner, 2026-10-17; before,
   a swap could fall in a later round, and those older plans still show their round). A
   plan shows only when it beats keeping; none means "Houden". An unavailable player in a
   swap gets one amber line, once, saying what the model assumes: out without a return
   date counts as out until the end of the half (owner, 2026-10-06), a return date
   bounds it, doubtful only lowers the next few days. Under the plans "Zelf een wissel doorrekenen"
   opens the calculator, and a plan whose swaps are all for the next round (every plan
   since 2026-10-17) has "Doorrekenen", which opens it with that plan filled in.
5. **Vorige ronde**: what the advice scored, and the prediction's points.
6. Footer: "Projecties van …", "Selectie van …" with a link to update it.

States:
- **No team**: "Welke 18 spelers heb je?", with a primary action "Kies je 18 spelers"
  (the picker) and a secondary action "Op de laptop: sync vanaf Scorito".
- **Advice being calculated** (a team, no recommendation yet): the lineup area shows
  "Advies wordt berekend…" and refetches every 5 s for a minute.
- **No legal lineup**: "Geen geldige opstelling mogelijk" and which positions fall short.
- **Between seasons / no round**: "Geen speelronde gepland."
- **Offline or error**: the last good data stays, with a small "niet bijgewerkt" line.

## Wissel doorrekenen (golden-sub calculator)

Settled in `/plan-design-review` on 2026-10-17 with the owner (plan and wireframe:
`~/.gstack/projects/kevin-eveleigh-topscout/designs/golden-sub-calculator-20261017/`).
`/gouden-wissels`, only in the locked stretch with subs left; the plan lives in the URL
(`?uit=…&in=…&terug=pid:ronde`), nothing about it is stored except a re-solve result.

- **A golden sub is always for the next round**, usually two at once to meet the price
  and position rules (owner, 2026-10-17). So a plan is **Eruit** (up to the subs left)
  and **Erin** (the same number): no rounds to pick, no pairs. The rules hold for the 18
  after all swaps, as in the transfer model: squad shape, budget (`max(budget, squad
  cost)` at the run's prices), club limit (`max(4, already held)`), nobody off the market
  comes in, at most the subs left.
- **Picking**: tapping "+ Speler eruit" or "+ aanvaller erin" opens the list in place
  (no pop-up): your 18 by position, or the candidates for the place an out opened,
  sorted by projected points from the next round to the end of the half ("552 ptn"),
  with club and price and a search. A candidate who breaks the budget or the club limit
  with the rest of the plan is greyed with the reason ("Al 4 van AZ.").
- **Blessures**: each out or doubtful player in the squad or the plan, what the model
  assumes, and "Terug in ronde" chips for the rounds left plus "niet". A chip is the
  user's guess: out before that round, fit from it (the model's own numbers for those
  matches, `projections/returns.py`), for this calculation only; it moves both sides
  (keeping him is worth more too). "Model aanhouden" drops it.
- **Vergelijking**: Houden (0), Jouw plan, the advice's plans and the re-solve's, each
  scored under the same guesses, best first; a plan for the next round loads on a tap.
  "Zoek de beste met mijn schattingen" (only with a guess) queues the advice's own
  solve on the guessed xp, swaps in the next round only, on the `solve` queue with the
  team's lock; "Zoekt… meestal binnen een minuut" while it runs, results kept for that
  user for a day and greyed ("opnieuw zoeken") once the guesses change.
- **Bottom bar** (sticky): the gain over keeping ("+11 punten boven houden", or "−161
  punten · Houden is beter"), "Plan … · Houden … (incl. 500 bonus)", or what is missing
  ("Kies wie erin komt: een aanvaller"), or the first broken rule in red. Then **"Ik heb
  dit gedaan"** with a confirm in the bar ("… vastleggen? Kost 1 gouden wissel (250
  bonus)"): the new 18 is saved and the subs count as used; a later Scorito sync wins.
- States: outside the locked stretch or without subs, one line ("Gouden wissels gelden
  vanaf ronde N", "Je hebt geen gouden wissels meer…"); while recalculating the last
  numbers dim; on an error they stay with "Niet bijgewerkt".
- Accessibility: the bar is `aria-live="polite"`, chip rows are labelled groups with
  `aria-pressed`, opening a list moves focus into it, greyed candidates are
  `aria-disabled` with the reason as their description; 44 px targets.

## Squad picker

Search by name or club and filter by position. Counters per position (`GK 2/2`, …)
come from the ruleset. Save stays disabled until the shape is complete. Prices are shown
but not checked (they moved after the lock). Pre-filled with the current squad when
there is one.

## /sync (the bookmarklet lands here)

It reads the payload from the URL fragment, posts it with the session and shows the
result ("Selectie voor ronde 9 ontvangen"). Signed out: it keeps the fragment in
sessionStorage, signs in, then continues. Errors show the server's reason. It also
accepts a pasted payload.

## Instellingen

Telegram (link or unlink, and whether it is linked), notification switches (nudge, T-30,
injuries, deadline moves, whether your captain starts), the bookmarklet (drag-to-bookmarks, with steps), the import
token for the direct-POST variant (create, rotate or revoke; shown once), the owner's
invite link, and sign out.

## Sign-in

Email field, then "Check je mail". The verify page posts the token and shows the clear
error for an invalid, used or expired link. `/join/<code>` shows the league's name
first.
