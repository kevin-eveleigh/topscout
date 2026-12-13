# Advice-changed alert

Status: resolved

## Why

Round 13 (2026-11-21): the Friday message (Fri 19:00) had Julian Brandt in the XI and
Tjaronn Chery on the bench. At 11:30 on Saturday a sportsgambler predicted lineup for
Ajax–ADO left Brandt out. His start chance fell from 51% to 30%, and the advice swapped
the two players. Nothing told the user. The T-30 alert at 16:00 shows Brandt's predicted
role under "Later dit weekend", but it doesn't show the advised XI, so the swap itself
was never said in any message.

How often this happens on prod (read-only, rounds 8–13, two users with messages):

| User | Round | Friday message | Advice changed | What changed |
|---|---|---|---|---|
| 1 | 8 | Fri 14:00 | same day 19:20 | captain |
| 1 | 12 | Fri 14:00 | same day 18:11 | XI (and bench, score) |
| 1 | 13 | Fri 19:00 | Sat 11:30 | XI (Brandt ↔ Chery) |
| 2 | 9 | Fri 14:00 | **8 seconds later** | bench and score only |
| 2 | 12 | Fri 14:00 | same day 18:11 | XI |
| 2 | 13 | Fri 19:00 | Sat 11:30 | XI |

So: about one round in two changes after the Friday message, once per round at most so
far, and never back and forth. All 6 were more than an hour before the T-30 alert. The
8-second case is a race: the message rendered the old advice just before a re-solve.

## What the user gets

A Telegram message (and an email when email is on), only when the advice they were last
*sent* has materially changed:

```
🔁 Advies gewijzigd · speelronde 13 (deadline za 21 nov 16:30)

Erin: Tjaronn Chery (NEC) · 36,6 verwacht
Eruit: Julian Brandt (AJA) · 47,5 → 29,6, verwachte opstelling: niet in de basis
Kapitein: ongewijzigd, Guus Til (×2)

<b>Basis</b> … <b>Bank</b> … <b>Tribune</b> …   (the lineup lines from the Friday message)

Zet je opstelling in Scorito.
[Open Scorito] [Open TopScout]
```

The reason after a player who leaves the XI comes from the advice's own explanation:
the lineup note (predicted or confirmed not starting), else the availability (injured or
doubtful), else just the expected points, old → new.

## The rules

1. **Starting point:** the advice in the last message that showed it for this round:
   the Friday message, or an earlier advice-changed message, on any channel. It's the
   newest advice row created at or before that message's `sent_at`, worked out by time,
   with no schema change. If a user never got an advice message for the round, nothing
   is sent.
2. **A material change:** a change to the set of XI players, the captain, or the
   match-of-the-week score (D1). A change to bench order or tribune alone doesn't count.
3. **Debounce:** planned 20 minutes after the new advice row (D3). When it's due, the
   renderer reads the latest advice again:
   - If a newer row exists, cancel with `superseded`; that row has its own message.
   - If the latest is materially the same as the starting point again, cancel with
     `unchanged`.
   - This also covers the 8-second race.
4. **Window:** only before the deadline. Nothing is planned once the T-30 alert is less
   than 15 minutes away; the T-30 alert carries the change instead (rule 5).
5. **The T-30 alert shows the change:** when the latest advice materially differs from
   the starting point, the T-30 alert adds the same "Erin / Eruit / Kapitein" lines (D4).
   This is the backstop for late changes.
6. **Key:** `advice:{user}:{round}:{rec_id}`, plus `:email` for email. One message per
   new advice row at most, so a lost or repeated tick adds nothing.
7. **After the deadline:** nothing new. The captain alert already covers his match.

## Where it goes

- `notify/plan.py`: `plan_advice_changes(session, now)`, called in `worker.tasks.tick`
  next to the other planners. It reuses `audience(..., "advice_changes")`,
  `channel_key`, `outbox.enqueue` and `recommend.latest`.
- `coach/round_selection.py` or `coach/recommend.py`: a single
  `material_change(told, now) -> Diff | None`, so the planner, the renderer and the T-30
  alert don't each compare advice rows their own way. `advice_roles` already lives in
  round_selection.
- `notify/render.py`: `advice_changed(session, row, now)` in the `render` dispatch.
  `final_call` adds the diff lines. `lineup_lines` is reused as is.
- `NotificationPref.advice_changes`, default on (D2), through migration
  `0014_advice_changes.py`, the prefs API in `api/coach.py`, and a switch in
  `web/src/pages/Settings.tsx` next to the others.
- `GLOSSARY.md`: "Advice changed" (a material change since the last advice message).
- Runbook: the new kind and its cancel reasons.

## Tests

Fake-clock tests through `tick`, as the existing alert tests do:

- Friday message sent, new advice with an XI swap: one message 20 minutes later on
  each of the user's channels, with "Erin" and "Eruit" lines.
- The advice goes back within the 20 minutes: cancelled `unchanged`. Two changes inside
  the 20 minutes: one message, about the newest.
- Only the bench order changed: nothing.
- A second material change after an advice-changed message: compared with that
  message, not with Friday's.
- No Friday message sent (switched off, or planned too late): nothing.
- A change 10 minutes before the T-30 alert: no separate message; the T-30 alert has
  the diff.
- The switch off: nothing.

## Decisions for the owner

- **D1 What counts:** recommended: XI players, captain, and the match-of-the-week score
  (users enter it in Scorito too). Bench order alone doesn't count, since it rarely
  matters.
- **D2 Its own switch, default on:** recommended, like every other alert kind. The
  alternative is to ride on the Friday message's switch.
- **D3 Debounce:** 20 minutes recommended. Re-solves follow the 10-minute projection
  runs, so 20 minutes lets a flip settle without making the user wait long.
- **D4 The T-30 alert shows the diff:** recommended, since it's the last moment the
  user can act.
- **D5 Who gets it:** everyone with the switch on (2 users with messages now).
  Owner-only first is the alternative.
- **Out of scope:** skipping the message when the user's own entered or synced lineup
  already matches the new advice. Only 1 sync has ever happened, so it isn't worth the
  branch yet.

## Comments

- 2026-11-21: built with D1–D5 as recommended and shipped as 0777672 (migration 0014 ran
  on prod). One addition: advice the Week page showed also counts as told, so a change
  the user already saw there is cancelled as `seen`.
