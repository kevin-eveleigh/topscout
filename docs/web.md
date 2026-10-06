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
- **Phone first**, 375 px wide, one column, 44 px touch targets. On a laptop the same
  column is centred, max 34 rem.
- **Rules come from `/api/ruleset`**; the web never hard-codes a squad shape or formation.

## Tokens

Carried over from the landing page: system font stack, `--bg #f6f7f4`, `--fg #1b1f1a`,
`--muted #5d665b`, `--line #dfe3dc`, `--accent #1f7a3a`, amber `#9a6a00` on `#fbf0d6`
(doubtful), red `#b3261e` on `#fbe4e2` (out). Dark mode: the landing page's dark palette.
Numbers use tabular figures and a decimal comma (`8,4`). Times are Europe/Amsterdam.

## Navigation

Two tabs at the bottom: **Deze week** and **Instellingen**. Sign-in, join, `/sync` and
the squad picker are full-screen flows outside the tabs.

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
   best first (since 2026-10-06; before, only the best), each with its swaps, its
   round(s) and the points it gains over keeping the +250 bonus per unused sub. A plan
   shows only when it beats keeping; none means "Houden". An unavailable player in a
   swap gets one amber line, once, saying what the model assumes: out without a return
   date counts as out until the end of the half (owner, 2026-10-06), a return date
   bounds it, doubtful only lowers the next few days.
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
injuries, deadline moves), the bookmarklet (drag-to-bookmarks, with steps), the import
token for the direct-POST variant (create, rotate or revoke; shown once), the owner's
invite link, and sign out.

## Sign-in

Email field, then "Check je mail". The verify page posts the token and shows the clear
error for an invalid, used or expired link. `/join/<code>` shows the league's name
first.
