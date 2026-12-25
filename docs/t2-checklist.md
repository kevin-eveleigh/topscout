# T2 checklist: game rules and the sync bookmarklet

Slice 1 needs a few answers only you can get, in your logged-in browser or the Scorito app. I pre-filled what public sources and Scorito's headers already say, so most items are a yes/no confirmation. Answers go into `docs/spike-results.md` and the ruleset YAML.

## Status (2026-09-22)

Answered: items 1–4 (no auto-subs; an exact score is 128 in total; scrapped trial rounds vary and none is announced for the winter; lock round 22 since ruleset v4, 2026-12-25; first read as 23) and item 6 (probe v1 on your team page). See `docs/spike-results.md` and ruleset v2.

Also answered:
- **Item 7:** members see only another member's previous round (points and lineup). The current lineup and captain are hidden until the deadline. In the locked stretch the squad is therefore visible; in the trial rounds rivals are hidden.
- **Item 8:** the owner uses a laptop browser for TopCoach and the Scorito app on the phone; an app-only friend can't run a bookmarklet.

Nothing is open. Probe v2 on your own team page would only confirm which `type` value means starter, bench or tribune, and a parser can derive that from the 11/4/3 counts.

## Already settled (no action needed)

| Question | Answer | Source |
|---|---|---|
| Golden subs | 2 per half-season; +250 for each one left unused at the end of the half; no separate cost | Owner, 2026-09-22; Scorito's 2026/27 deadlines page ("250 punten per ongebruikte wissel") |
| Super-captain rounds | 4 per season ("4 Super Weekends", captain 300%); 11, 17, 26 and 34 in 2026-27 per Scorito's round data | Scorito TopCoach game page; `market_rounds.captain_factor` |
| Lineup scoring | 11 starters 100%, 4 bench 50%, 3 tribune 0% | Scorito TopCoach game page |
| Can a bookmarklet POST cross-origin *today*? | Yes, per the headers. The **enforced** CSP is `default-src 'self' wss: https: 'unsafe-inline' 'unsafe-eval'`, so `connect-src` allows any `https:` origin. The probe confirms this in a real page | `curl -I https://www.scorito.com/footballmanager`, 2026-09-22 |
| …but for how long? | A much stricter **report-only** CSP is already deployed. Its `connect-src` allowlist doesn't include us, so a POST would break the day Scorito enforces it. Meanwhile every POST sends a violation report naming our domain to `cspviolations.scorito.com` | Same headers |

## Please verify (about 15 minutes)

### Game rules
1. **Bench auto-subs.** Does a bench player replace a starter who doesn't play, or does the bench simply score 50%? The public pages mention no auto-subs. Look in TopCoach → Spelregels for "automatisch" / "invaller".
   Answer: ☐ no auto-subs, the bench just scores 50%  ☐ auto-subs (describe)
2. **Match of the week.** Is 128 for the exact score the *total*, or is it added to the 64 for the right outcome (192 in total)? A past round's points breakdown where you predicted the exact score shows it.
   Answer: ☐ 128 total  ☐ 64 + 128 = 192
3. **Trial rounds.** Scorito's deadlines page says the two worst scores of the trial rounds (1–4) are dropped. Does the same apply to the second-half free rounds (18–21 or 18–22)?
   Answer: ☐ yes  ☐ no  ☐ not stated yet
4. **Second-half lock round.** Round 22 (deadline 2027-02-12) or 23? Scorito's `gamePhase` says team selection closes 2027-02-05. This likely can't be answered until Scorito publishes the winter deadlines, so I've kept it provisional in the ruleset. Just note it if you've seen anything.
5. **Second-half budget.** Scorito's `gamePhase` said 50M until the winter window opened on 2026-12-18, then 45M (parity alert #2004): ruleset v3, 2026-12-19.

### Bookmarklet (run the probe)
Install once: create a bookmark and paste the whole contents of `tools/scorito-probe.bookmarklet.txt` as its URL. The readable source is `tools/scorito-probe.js`.

The probe only reads. It copies a JSON report to your clipboard containing:
- your own lineup responses (field names and values);
- the Scorito API endpoints the page called;
- the result of one dummy POST (`{"probe":1}` to httpbin.org, so no TopScout domain appears in Scorito's CSP reports).

It never sends your token or team anywhere.

6. **Your team page.** Open your TopCoach team page, reload it, wait for the players to appear, then click the bookmarklet. Paste the report into the chat. It answers: POST allowed or blocked, and which fields carry starter / bench / tribune / captain.
7. **A poule member's team, before the deadline** (any day before Friday's deadline). Open your poule, open another member's team, and run the probe there too. Paste the report, and say whether you could see their squad at all.
   Answer: ☐ members' squads visible before the deadline  ☐ only after
8. **Mobile.**
   - a. Does TopCoach work at scorito.com in mobile Safari/Chrome, or only in the Scorito app?
   - b. If the browser works, can you run the bookmarklet there? On iOS: bookmark any page, then edit its URL to the bookmarklet text.
   - c. Does the app have an "open in browser" or share option?
