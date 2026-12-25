# The web app (slice 5): design spec

Settled in `/plan-design-review` on 2026-09-24 with the owner. Wireframes:
`~/.gstack/projects/kevin-eveleigh-topscout/designs/this-week-20260924/board-v3.html`.

## Principles

- **Dutch** throughout (web, email, Telegram). The owner's ops alerts stay English.
- **What you fielded, when you say so** (owner, 2026-10-26; before, "Squad, not lineup",
  2026-09-24). TopScout knows your 18 and advises your lineup. Scorito gets nothing back and
  nobody syncs every round, so you tell TopScout what you fielded: "Ja, opgesteld" (the
  advice as it stands) or your own basis, bank, tribune, captain and prediction (see
  "Jouw opstelling" below). It is stored like a sync, as the round's selection with source
  `manual`; the newest of a sync and an entry wins (`coach/lineup.py`). Nothing entered
  means unknown, never "used the advice": such a round has only the advice's points. Still
  no swap advice relative to your lineup. The golden-sub calculator's **"Ik heb dit
  gedaan"** (owner, 2026-10-17) records golden subs made in Scorito, a squad change.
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
squad picker, the golden-sub calculator, "Opstelling invullen" and "Alle rondes" are
full-screen flows outside the tabs.

## Deze week (home)

Top to bottom (owner's order):
1. **Speelronde N**, the deadline (`vr 9 okt 20:00`) and a live countdown. A moved
   deadline shows "verschoven, was …".
2. **Nieuws over je spelers**: one line per player who is out or doubtful, or changed in
   the last 7 days (red dot for out, amber for doubtful, green for fit again), with the
   reason, expected return and when it changed. Hidden when there is nothing. A player
   with reports in Opstellingsnieuws gets a link there ("2 berichten ↓"); without
   reports the row is exactly as before.
3. **Advies** on a pitch (owner, 2026-09-24: "more in the direction of Scorito", not a
   copy): the XI in formation, forwards at the top, each player as a shirt in his club's
   colours with a C badge for the captain and a red or amber dot when something matters
   (out, doubtful, bench expected, not on the market). Under the shirt his surname and
   two rows (B2, owner 2026-10-26: people kept asking what the numbers meant): **"xP
   68,0 93%"**, the expected points and the start chance as coloured text (green from
   70%, amber from 40%, red below), and **"vs AZ +7%"** ("bij AJA" away, "+1" for a
   second match, "speelt niet" without one), the points if he starts in this match
   against his normal match, the detail's "t.o.v. normaal" (green from +10%, red from
   −10%, else grey). Five shirts side by side and the bench get slightly smaller type
   so the rows fit at 375 px. The formation (e.g. 3-4-3) sits above the pitch, and under
   the title the key: "xP verwachte punten · % kans op een basisplaats · vs/bij de
   tegenstander, met ± t.o.v. een normale wedstrijd. Tik op een speler voor meer
   informatie." Bench (telt 50%) and tribune follow as smaller shirts on a dark strip.
   "Mijn opstelling" and the editor draw the same shirts. **Tap a player** for the detail under the pitch
   (variant B, owner 2026-09-25): a bar of start / invaller / speelt niet, the points in
   each case, "meestal tussen X en Y" (the model's own 10th-90th percentile, floored at
   0), the match against his normal match, and the captain's double. **"Hoe is dit
   berekend?"** opens the tables behind every number, read back from the run's stored
   explanation (`projections/explanation.py`): his recent club matches with their
   weights, last season, the price estimate and the formula for the start chance, then
   (since 2026-09-26) the fitted situation factors ("situatie": last match started, came
   on, missing lately, the match back, position and price) that turn v1's chance into
   the one the xp uses; per
   point type his own average, the estimate, the blend, the match factor and the result,
   for a start and for a sub appearance; and the final sum. Only point types that count
   for his position appear.
   **Jouw opstelling** (A2 with the C1 editor, owner 2026-10-26; board:
   `lineup-history-board.html` in the session notes): under the dugout a dark bar asks
   "Staat dit zo in Scorito?" with **Ja, opgesteld** (stores the advice) and **Anders…**.
   Once entered, the bar says "✓ Zo opgesteld in Scorito · <when>" ("Gesynct uit Scorito"
   for a sync) or "Je stelde anders op: n verschillen · −38 verwacht · Bekijk", and an
   **Advies | Mijn opstelling** switch with "Wijzigen" sits above the pitch. "Mijn
   opstelling" draws your lineup on the same pitch, a player not as advised with an amber
   name tag, and under it the round on expected points, as "Vorige ronde" shows it on real
   points (owner, 2026-11-01, a friend's request): "Verwacht: jij 1.005, het advies 1.043
   · −38" and the table "Waar het verschil zit", each differing player's role and expected
   points on both sides, then the prediction's. Expected points are the advice's
   projection per player (`xp`) at the weight his role scores at (bench 50%, captain at
   the round's factor, tribune 0); a prediction's are its expectation on the goal rates
   the advice's pick came from, so the pick is never beaten. Whole points. Without those
   numbers the differences stay in words ("Basis: Chery i.p.v. Taylor", "Kapitein: Til
   i.p.v. Pepi", "Voorspelling: 1-1 i.p.v. 2-1"; a swap counts once). When the advice changes after you
   entered, the bar says so with **Nieuw advies gebruiken** and **Wijzigen**.
   **Anders…** and **Wijzigen** turn the pitch into the editor in place: tap a player, then
   the one to swap him with (the bar on top says "Taylor wisselen: tik een speler op de
   bank of tribune"). A swap keeps 11 / 4 / 3, so only the formation can break: partners
   that keep it legal get a dashed outline, the others are greyed with the reason under
   the pitch ("De Busser kan niet: dan 2 keepers in de basis."). A chosen basis player
   gets "Maak kapitein"; a captain moved out of the basis leaves no captain, and saving
   waits for one. The match of the week has two steppers (0-20), starting at the
   advice's pick. A sticky bar above the tabs: "Gelijk aan het advies" or "n verschillen
   met het advies · terug naar het advies", **Opslaan** and **Annuleer**.
4. **Kapitein en voorspelling**: captain (x2 or x3), expected total, and the match of
   the week with the pick (no points blurb). In a super-captain round (x3; owner,
   2026-10-26) the section is "Superkapitein en voorspelling", its panel is outlined in
   the accent, a line says "Superkapitein-weekend · je kapitein telt deze ronde ×3 in
   plaats van ×2", and the label reads "superkapitein ×3".
   **Opstellingsnieuws** (slice 7, `docs/designs/news-layer.md` DR1-DR18): what club-close
   outlets report about your own players' availability and role, read by an LLM into
   quoted claims that code checks. Only while the news layer is open to you
   (`TOPSCOUT_NEWS_ENABLED`, and `TOPSCOUT_NEWS_FEED`: the owner alone until it is set to
   `everyone`); otherwise the section, its links and the week payload's `news` key don't
   exist. Under the title, `.faint`: "Berichten uit de media. Nog niet meegerekend in je
   advies en kansen." Reports never change a percentage, the advice or a shirt's dot.
   - **Groups** carry the round number: before round N's deadline "Speelronde N"; after
     it "Speelronde N · nog te spelen" (its matches not yet kicked off) above
     "Speelronde N+1". A block leaves at its match's kickoff.
   - **Blocks**, one per player and match, newest report first, in the page's `.news`
     rows: name, club label, the match ("zo 25 okt vs PSV 14:30", "bij" for away). Under
     it one line per source and kind, role before availability, led by the result as a
     pill: green "Basis" / "Fit", amber "Bank" / "Twijfel", red "Valt af" / "Niet in
     selectie" (a reason in brackets), then "1908.nl · 3 u". A trusted source's line says
     **betrouwbaar**; the others carry no label (owner, 2026-11-27: DR10's "gerucht" on
     every line said nothing while no source had earned trust, and the section keeps only
     its heading and one line). The quote sits under its line, clamped to two lines; a tap opens it and
     "Lees het artikel". "Bronnen zijn het oneens" when two sources disagree on the same
     kind, or one has him out of the squad and another in it (fit again next to "op de
     bank" is no clash). "Eerder (n)" lists the claims a source replaced. A claim the
     outlet took back stays, its pill an outline struck through, "ingetrokken za 11:20", for the rest of the
     round.
   - **Confirmed lineup**: once in, the block's first line says "Bevestigd: bank" (basis,
     niet in de selectie, or "niet in de basis" when the lineup lists no bench), and each
     claim gets ✓ or ✗ (aria-labels "klopte", "klopte niet"), by the rule the leaderboard
     scores with. A claim the lineup can't settle gets no mark.
   - **Empty**: "Geen opstellingsnieuws over je spelers · bronnen bekeken om 14:05" (the
     oldest last successful check among the sources). A source that lags (not checked
     for 6 hours, or extraction blocked) is no longer said on the week page (owner,
     2026-11-27); the admin's news strip shows it. The feed's `stale` flag stays in the API.
   - The player detail under the pitch gets "2 berichten in Opstellingsnieuws ↓" when he
     has reports.
   **Your 18 locks** (since 2026-12-25): in the round whose deadline locks the squad (22 in
   2026-27) an amber notice on top says which rounds it locks for. That round has no golden
   subs: everything can still change until the deadline.
   **Gouden wissels** (locked stretch, after the locking round): the golden subs left and up to three plans,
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
5. **Vorige ronde**: what the advice scored, and the prediction's points. It reads
   "Huidige ronde … (nog niet alle wedstrijden gespeeld)" until every match is played (or
   Scorito calls the round definitive), whether or not anyone synced. With what you
   fielded (B2, owner 2026-10-26): "Ronde 9: jij scoorde 499, het advies 506 · −7" and a
   table "Waar het verschil zat" of only the players whose role or captaincy differed
   (role and points counted on both sides) and the prediction when it differed; "je
   gebruikte het advies · 506 punten" when it was the advice; nothing entered: "Wat
   stelde jij op?" with **Advies gebruikt** and **Invullen**. Both predictions count on
   the score so far while the match is on. "Bekijk het advies" stays; under it "Alle
   rondes →" and "Wijzigen".
6. Footer: "Projecties van …", "Selectie van …" with a link to update it.

States:
- **No team**: "Welke 18 spelers heb je?", with a primary action "Kies je 18 spelers"
  (the picker) and a secondary action "Op de laptop: sync vanaf Scorito".
- **Advice being calculated** (a team, no recommendation yet): the lineup area shows
  "Advies wordt berekend…" with the same moving bar as the screenshot read (owner,
  2026-11-23) and "Je mag deze pagina sluiten: het advies staat klaar als je terugkomt"
  (the solve is a server job), "duurt langer dan normaal" after a minute, and refetches
  every 5 s. The same while the golden subs are re-solved for another count of subs used
  ("Advies wordt herberekend voor je 2 wissels…", owner, 2026-11-27).
- **No legal lineup**: "Geen geldige opstelling mogelijk" and which positions fall short.
- **Between seasons / no round**: "Geen speelronde gepland."
- **Offline or error**: the last good data stays, with a small "niet bijgewerkt" line.

## Opstelling invullen and Alle rondes (owner, 2026-10-26)

- **`/opstelling/:ronde`**, outside the tabs: any round of the season up to the coming one,
  with the editor of "Jouw opstelling" ("Wat je in Scorito had staan. Begint bij het
  advies." / "Ingevuld <when> · Wissen"). Saved after the deadline, the round is scored at
  once. A round without an advice (before you had a team) can't be entered.
- **From screenshots** (owner, 2026-11-23), in the editor wherever it opens (here and
  "Anders…"/"Wijzigen" on Deze week), where the server reads screenshots: "Uit
  Scorito-screenshots" reads them like the squad import (the same moving bar), then
  matches every tile to the round's 18 (`fromRead` in `lineup.ts`: the read match, else
  the one namesake in this squad, else the surname at that position, else the one left
  when the market found no one; a player the market did place outside these 18 is never
  matched by surname). The round is the one you are editing, whatever is on the
  screenshots (owner, 2026-11-23); another number read on them turns the notice amber
  ("Er stond ronde 9 op: klopt dat?"). All or nothing: a player
  not in this round's squad (a golden sub not entered yet), someone missing, the wrong
  11 / 4 / 3 or an illegal formation leave the editor as it was, with the reason. A good
  read only fills the editor ("Overgenomen uit je screenshots… Controleer het en tik
  Opslaan"; gone again at "terug naar het advies"); the captain is left open when
  unreadable and the prediction is never on them. Opslaan waits while they are read.
- **`/rondes`, "Alle rondes"** (D1), outside the tabs: a summary ("Seizoen 2026-27 · 5 van 9
  rondes ingevuld · 2× het advies gebruikt", the gap in large type, "jij 2.534 · advies
  2.527", counted only over finished rounds you entered: like for like), then a table
  Ronde | Jij | Advies | ±, newest first, lineup plus prediction. "= advies" marks a round
  you played as advised, "loopt nog" one still being played; a round not entered shows
  "Invullen" (or "–" without an advice). Tap a round that differed for the same table as
  Vorige ronde and "Wijzigen". Private: nothing is shared with the league.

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

Owner, 2026-11-02 (proposals A and B of the "Selectie kiezen" canvas together; new
friends gave up on the old one, a search list of 60 players): a tally per position
("Keepers 1/2", …, from the ruleset), then the clubs as tiles in their shirts with a count
of your picks. A club opens a sheet from the bottom with its players by position, each
with + or ✓. Typing in "Of zoek op naam" swaps the tiles for matches (accents don't matter:
"sutalo" finds Šutalo). Under it, "Je selectie" on a pitch, forwards at the top, with a
dashed shirt for every place still open; tapping a shirt opens that position's sheet,
grouped by club with the clubs as filter chips. A full position greys out its +. The
whole market (some 500 players) loads at once from `/api/players`. Save stays disabled
until the shape is complete. Prices are shown
but not checked (they moved after the lock). Pre-filled with the current squad when
there is one. Picks not saved yet stay in this browser for a week (since 2026-11-01:
on 30 Oct a new friend left the picker, likely to look the squad up in the Scorito app,
and lost every pick): back on the page they return with "Je keuze van … staat nog
klaar · Opnieuw beginnen"; saving clears them.

## Screenshots from Scorito (`/selectie/screenshot`)

Owner, 2026-11-02 (proposal C; "squad and lineup" until 2026-11-23, now the squad only):
for friends who only use the app.
The steps (open your team, screenshot the pitch, scroll and screenshot bench and stand),
then "Kies screenshots" (one to three). The browser scales them to a 1568 px JPEG and
posts them to `/api/team/screenshot`, which reads every tile with Haiku
(`TOPSCOUT_SCREENSHOT_MODEL`) in one call and matches it to the market by surname,
position and the bold club, else either club in the match, else a near surname at that
club and position. Nothing is stored, the images least of all. Six reads per user, then
one per ten minutes; off (503, and the entry points hidden via `/api/me`
`reads_screenshots`) without an API key.

While it reads (owner, 2026-11-23: people may leave or refresh): a bar that eases toward
the end without ever reaching it, a sheen that keeps moving (off under reduced motion), a
step line, "Laat deze pagina open", a "duurt wat langer" line after 20 s, and the browser
asks before leaving.

The check: "17 van 18 herkend", a question per namesake ("We lazen ‘Schouten’. Welke
bedoel je?"), the ones not found, and basis, bank and tribune as chips with the captain.
Every chip can be tapped (owner, 2026-11-23): a sheet "Wie is ‘Goes’?" with the
namesakes and the read club's players at that position first, and a search over the
market; a player already on another chip can't be picked twice; a player not found is
filled in the same way instead of in the picker.
A full squad: "Selectie opslaan" saves the squad only (`/api/team/squad`), and the advice
is solved for it. The lineup on the screenshots is not saved (owner, 2026-11-23: you set
the round's lineup after seeing the advice, on Deze week, where the editor can read
screenshots too). An unfinished squad goes to the picker as its draft ("Verder in de
keuzelijst (16 van 18)"); a complete one can go there too ("pas je selectie aan in de
keuzelijst"). Entry points: the first button on Deze
week without a team, and "Sneller: screenshots uit de Scorito-app" in an empty picker.

Spike, 2026-11-02, on the owner's two screenshots: 18 of 18 read and matched in 3 of 3
runs, sections and captain included, 8-10 s, about $0.002 a read.

## /sync (the bookmarklet lands here)

It reads the payload from the URL fragment, posts it with the session and shows the
result ("Selectie voor ronde 9 ontvangen"). Signed out: it keeps the fragment in
sessionStorage, signs in, then continues. Errors show the server's reason. It also
accepts a pasted payload.

## Instellingen

Telegram (link or unlink, and whether it is linked), notification switches (nudge, T-30,
injuries, deadline moves, whether your captain starts, and, only while the news layer is
open to you, "Vroeg bericht over je kapitein": after the deadline, a trusted source's
report that he won't start, with the same alternatives; the confirmed lineup still
follows), the bookmarklet (drag-to-bookmarks, with steps), the import
token for the direct-POST variant (create, rotate or revoke; shown once), the owner's
invite link, and sign out.

## Sign-in

Email field, then "Check je mail". The verify page posts the token and shows the clear
error for an invalid, used or expired link, unless you are still signed in in that
browser: then it just takes you in (since 2026-11-01; two new friends tapped a used link
again and got "Link al gebruikt" while signed in). `/join/<code>` shows the league's name
first.

An address without an account gets the same "Check je mail", and becomes an access request
(since 2026-12-25): the owner gets one mail about it and invites or dismisses it on the
admin page's Users tab (docs/runbook.md).

## Admin: the News tab

The server-rendered admin (English, tailnet only, `/admin?tab=news`), slice 7 (DR7,
DR12, DR14-DR17):

- **Status strip**: news on/off · feed audience · API key · eval passed for this prompt,
  model and golden set, or waiting · spend against the month's cap · last news payload.
  A pill that isn't ok says what to do (`topscout news eval`, a `.env` line) or links
  to the open alert.
- **Sources**: name, clubs or "general", kind, collection (collecting, paused by owner,
  paused: robots, off when new), trust (with "set by owner" and the rule's proposal),
  last article, a `no_body` count, the discovery error. "Add source" and each name open
  `/admin/news/source/<id>` (`new`): identity, a required coverage choice (General or
  the clubs), discovery (method, URL, interval), other hosts, an article-link pattern,
  notes. Errors sit next to their field. A new source is saved off; "Test discovery"
  queues one discovery on the news worker and shows "23 links · 21:40" (or the error)
  after a reload, flagged when it tested an older version. Collection and trust are
  separate controls: Pause / Resume (which re-checks robots.txt in the worker), and
  Watch / Trust / Drop ("Its reports leave the feed and it is no longer fetched; its
  history stays on the leaderboard."). A trust state set by hand shows "set by owner ·
  Clear" and pauses the rule. A proposal has Accept and Keep; a stale or repeated
  answer is refused.
- **Leaderboard**: per window (Lineup, Captain), sorted by the gain over the baseline:
  informative claims "n=7 of 10" (greyed below the minimum), gain, first, last useful
  call, and the earliness clock in use. The evidence (right, wrong, agreeing, copies,
  unknown baselines, the doubtful Brier, warnings sent and right) is on the source's
  page.
- **Claim review**: read-only, newest 50, filtered by reason with counts (unmatched
  player, no fixture, quote not found, unsupported value, past match, held, withdrawn,
  extraction failed), each with the source, the article and payload, the quote and the
  proposed player and match. No approve button: fixes go into the matching rules or a
  re-extraction.
