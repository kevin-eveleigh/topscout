# TopScout runbook

How the production box is set up, deployed, watched and restored. Everything in `deploy/`
and `compose.prod.yaml` was rehearsed locally on 2026-09-23: a good deploy, a broken
deploy that rolled itself back, the heartbeat reaching `/healthz`, and a restore drill
on the real imported history.

## One-time setup: status

| Step | Status |
|---|---|
| GitHub repo `kevin-eveleigh/topscout` (private) | ✓ 2026-09-23 |
| VPS: Ubuntu 26.04, x86-64, 2 vCPU / 3.7 GB, user `ubuntu` in the `docker` group; ufw allows 22, 80 and 443; password SSH off | ✓ set up by the owner |
| `/srv/topscout` with `deploy/`, `backups/` and `.env` (mode 600; the Postgres password was generated on the box and never left it) | ✓ 2026-09-23 |
| DNS `topscout.keyup.nl` → 57.131.155.216; Caddy got a Let's Encrypt certificate on first start | ✓ 2026-09-23 |
| healthchecks.io dead-man switch: 5-minute period, pinged by the `alerts` worker | ✓ first ping 2026-09-23 12:20 UTC |
| First deploy (image built on the box from commit `72cf802`, since GHCR is private) | ✓ 2026-09-23 |
| Legacy history (a data-only dump of the dev import: 455,906 rows at revision 0002) | ✓ 2026-09-23 |
| Restore drill on production | ✓ 2026-09-23 |
| Deploys from CI: pinned host keys, a CI key authorised on the box, a per-job registry login | ✓ first automatic deploy 2026-09-23 (`32c1f49`) |
| Backups: the VPS provider's nightly backup (owner's choice, 2026-09-23), plus a dump before every deploy | ✓ |

**How deploys from CI are wired** (done 2026-09-23). The repository variables are `VPS_HOST`, `VPS_USER`, `VPS_KNOWN_HOSTS` (the box's host keys, pinned) and `DEPLOY_ENABLED`, and the secret is `VPS_SSH_KEY`. The deploy job skips with a warning whenever the secret is missing. Note that a run keeps the secrets it was created with. The owner did these two steps; repeat them to rotate the key:

1. Authorise the key on the box, restricted to running commands:

   ```
   (printf 'no-port-forwarding,no-agent-forwarding,no-X11-forwarding,no-pty '; cat ~/.ssh/topscout_ci.pub) | ssh topscout 'cat >> ~/.ssh/authorized_keys'
   ```
2. Give the private key to GitHub:

   ```
   gh secret set VPS_SSH_KEY --repo kevin-eveleigh/topscout < ~/.ssh/topscout_ci
   ```

After that, the private key file on the Mac can be deleted; GitHub holds the only copy it needs. The deploy job logs the box into GHCR with GitHub's own per-job token and logs out when it's done, so no long-lived registry credential ever lives on the box. To deploy without a code change, run `gh workflow run ci.yml --repo kevin-eveleigh/topscout`.

## Deploying

Every push to `main` that passes CI deploys itself: `deploy/deploy.sh <sha>` pulls the
image, runs `migrate` to completion, starts the API and the four workers (alerts, solve,
default, news), and waits up to 90 s for the API's health check.

- **If it isn't healthy**, it redeploys the previous tag (`.deployed-tag`) and fails the job.
- **After a good deploy it removes old images**, keeping the newest three tags (always this
  one and the previous) plus `:deployed`. Until 2026-10-06 nothing did: 42 images and a
  build cache had taken 8 GB, and the one-time cleanup took the disk from 39% to 22%.
- **Migrations only ever expand** (D16). CI blocks any revision that drops, renames or
  retypes unless it is marked `Contract:`. So the previous image always runs against the
  newer schema; its `migrate` step sees the database is ahead and does nothing.
- **After editing `.env`:** `docker compose -f compose.prod.yaml up -d` restarts the
  running version with the new settings. The compose file's default tag is `:deployed`,
  which `deploy.sh` points at whatever it deployed. (Until 2026-09-24 the default was
  `:main`, a stale build on the box: a plain `up -d` rolled production back.)
- **Manual deploy or rollback:** `ssh topscout /srv/topscout/deploy/deploy.sh <sha>`.
- **Caddy binds the public address only** (`TOPSCOUT_PUBLIC_IP=57.131.155.216` in `.env`):
  `tailscale serve` holds port 443 on the Tailscale address, and a wildcard bind fails
  whenever tailscaled starts first. That happened on the reboot after the automatic
  updates of 2026-09-25: the site was down for 7 hours while everything else ran. A new
  box or IP needs this line updated.
- **The site is watched from the inside too:** the alerts worker fetches
  `https://topscout.keyup.nl/healthz` every 5 minutes; two failures in a row open a
  critical `site_down` owner alert (Telegram, and the healthchecks.io owner-alerts check),
  which resolves itself when the site answers. The image must be on the box already, or a `docker login ghcr.io` must be in effect.

## Watching

- `https://topscout.keyup.nl/healthz` checks the database and the oldest waiting job per
  queue (it degrades past 300 s, and `watch_queues` alerts you; see below). It also reports the heartbeat's age without judging it:
  healthchecks.io owns that alarm.
- `docker compose -f compose.prod.yaml logs -f worker-alerts` (or `api`, `worker-solve`, …).
- Every service restarts itself (`restart: unless-stopped`).

### Stuck jobs and backed-up queues

A worker that dies mid-job (a reboot, or a deploy that kills a job still running after
docker's 10 s stop) leaves that job `doing`. If the job holds a lock (`news`,
`projections`, `notify`, a parse), everything behind that lock waits. On 2026-11-04 a
reboot left `news_tick` 114250 `doing`: 741 news ticks queued behind it, `/healthz`
answered 503 for 2.5 days, and every deploy would have rolled back. The 17:10 UTC deploy
on 2026-11-06 did the same to `news_tick` 122068.

`watch_queues` (alerts worker, every minute) now handles this:

- **Stalled jobs are freed.** A `doing` job counts as stalled when its worker hasn't
  sent a heartbeat for `TOPSCOUT_STALLED_JOB_AFTER_S` (300 s; a live worker beats every
  10 s, even during a long job), or it has no worker (a starting worker prunes the dead
  ones) and started that long ago. It fails, which frees its lock. A periodic task's
  next tick does the same work. `parse_payload`, `refresh_projections`, `recommend_team`
  and `golden_sub_search` are safe to run again, so they go back to `todo` once (only if
  they never ran out before). Anything else fails and is not rerun. The owner gets one
  info notice (`stalled_jobs`) listing the jobs, which resolves itself a day later.
- **A backed-up queue alerts.** When a queue's oldest due job has waited past
  `TOPSCOUT_QUEUE_LAG_MAX_S` (300 s, the same limit `/healthz` uses), a warning
  `queue_backlog` alert opens for that queue (Telegram and healthchecks.io). It
  resolves when the queue catches up. This also catches a job that hangs on a live
  worker, which the stall check leaves alone.
- **A stuck queue holds one tick, not hundreds.** Every periodic task has a queueing lock
  named after it, so while one tick waits the scheduler skips the next ones.
- **Blind spot:** if the alerts queue itself is stuck, nobody can send the alert. Then
  the heartbeat (also on that queue) stops, and healthchecks.io's dead-man switch tells
  you.

By hand, on the box (`docker compose -f compose.prod.yaml exec -T db psql -U topscout -d topscout`):

```sql
-- what is running, on which worker, since when
SELECT j.id, j.queue_name, j.task_name, j.lock, j.worker_id, w.last_heartbeat,
       (SELECT max(at) FROM procrastinate_events e WHERE e.job_id = j.id AND e.type = 'started') AS started
FROM procrastinate_jobs j LEFT JOIN procrastinate_workers w ON w.id = j.worker_id
WHERE j.status = 'doing' ORDER BY j.id;
-- fail one whose worker is gone (never one on a live worker: its task is still running)
SELECT procrastinate_finish_job_v1(<id>, 'failed', false);
```

## Backups

- **Nightly: the VPS provider's backup of the whole box** (owner's choice, 2026-09-23). Postgres recovers from such a snapshot the way it recovers from a power cut.
- **Before every deploy**, `deploy.sh` dumps the database to `backups/pre-deploy-<time>-<sha>.dump` and keeps the newest three (`TOPSCOUT_KEEP_DUMPS`), removing older ones before it dumps. It refuses to deploy when the dump (about the size of the last one, plus a fifth) would leave less than 5 GB free (`TOPSCOUT_MIN_FREE_GB`), and when the dump itself fails. Until 2026-11-27 it kept them 14 days: 25 dumps of ~1.3 GB filled the 38 GB disk, Postgres could no longer write, the workers stalled and `/healthz` answered 503 for about three hours. If a deploy stops on space, look at `df -h /` and `backups/` (the manual `topscout-*.dump` files are never removed by the deploy). Restoring one undoes a bad migration without rolling back the whole box:

  ```
  docker compose -f compose.prod.yaml stop api worker-alerts worker-solve worker-default worker-news
  docker compose -f compose.prod.yaml exec -T db pg_restore -U topscout -d topscout --clean --if-exists < backups/<dump>
  docker compose -f compose.prod.yaml start api worker-alerts worker-solve worker-default worker-news
  ```
- **On demand:** `./deploy/backup.sh` writes a dump (and copies it off the box if `RESTIC_REPOSITORY` is ever set).
- **Restore drill:** `./deploy/restore-drill.sh backups/<dump>` restores into a throwaway database and prints the revision and row counts. Last run on production: 2026-09-23 (a 9.6 MB dump, revision 0002, all counts matching).

## Ingest and the fetch agent (slice 3)

**How data arrives.** Scorito only answers residential IPs, so the **agent** on the owner's laptop fetches it and uploads the raw payloads to `POST /ingest`. The box fetches blessuresenschorsingen.nl, fcupdate.nl, sportsgambler, the odds API and FotMob itself, on the worker's schedule. Every payload is stored raw before it is parsed (D4): `raw_payload` rows, then normalized rows that name their `raw_payload_id` and `parser_version`.

**T11 (owner's call, 2026-09-23): hard stop, clean start.** Laravel has no scheduler on the laptop and Strato's Scorito pipelines are kill-switched, so Laravel fetches Scorito only when the owner triggers it by hand. Don't trigger Laravel's Scorito pipelines while the agent runs: one residential IP never fetches Scorito twice (D17).

### One-time setup (owner)

1. **Token.** On the box: `docker compose -f compose.prod.yaml exec api topscout token create --name laptop`. It prints the token once.
2. **Install the agent on the Mac**, from the repo:

   ```
   uv tool install --reinstall ~/TopScout/topscout
   topscout agent set-token      # paste the token twice; it goes into the login keychain
   topscout agent check          # 200 {"token": "laptop", "sources": ["scorito."]}
   topscout agent install        # launchd wakes it every 5 min; logs in ~/Library/Logs/TopScout/agent.log
   ```
   After a code change: `uv tool install --reinstall ~/TopScout/topscout`, then `topscout agent install` again if the launchd interval changed.
3. **healthchecks.io**: two new checks, with their ping URLs in `/srv/topscout/.env` (no redeploy needed beyond `docker compose -f compose.prod.yaml up -d`):
   - `TOPSCOUT_HEALTHCHECKS_AGENT_PING_URL`: period 1 day, grace 1 day. It is pinged on accepted agent uploads, so it alerts after 2 days without the agent, even if the box itself is down.
   - `TOPSCOUT_HEALTHCHECKS_ALERTS_PING_URL`: period 15 min, grace 30 min. It gets a success ping while no owner alert is open, and `/fail` with the list when one is (parity mismatch, stale data, parse errors). Until Telegram in slice 5.
4. **Admin page over Tailscale.** The api also listens on the box's loopback (`127.0.0.1:8081`); public Caddy only redirects `/admin` there: set `TOPSCOUT_ADMIN_URL=https://topscout.<tailnet>.ts.net/admin` in `.env` (without it `/admin` goes to the home page). On the box: `sudo tailscale serve --bg --https=443 http://127.0.0.1:8081`, then open `https://topscout.<tailnet>.ts.net/admin` from the Mac.
5. **Odds API (optional).** `TOPSCOUT_ODDS_API_KEY` in `.env` turns on the free `/events` kickoff check (T8 groundwork). `TOPSCOUT_ODDS_QUOTES_ENABLED=true` also fetches prices twice a day (2 credits a call); leave it off while Laravel still uses the same key.

### Day to day

- `topscout agent status` / `plan`: what the agent knows and what is due next. `topscout agent run` fetches now.
- On a Cloudflare challenge the agent backs off 6 hours by itself. If the server is down, payloads wait in the agent's spool and go up first on the next run.
- Admin page, in tabs (`/admin?tab=…`): Overview (open alerts, sources and their age), Users, Leagues, Data (the agent's last upload, payloads, parse errors, ruleset parity), Projections, Availability (unmatched injury names, latest changes).
- **Users** (admin page): invite someone by email (a personal join link that works once, for 7 days; the page also shows the link, to pass on yourself), revoke an open invite, disable (signs them out everywhere; enable lets them sign in again) or delete a user with all their data. The owner can't be disabled or deleted. Signing up always lands someone in a league.
- **Access requests** (admin page, Users; the tab shows how many are open): an address without an account or an open invite that asks for a sign-in link on the login page. The visitor gets the same answer as everyone. The first attempt mails `TOPSCOUT_ACCESS_REQUEST_MAIL_TO` (default `topscout@keyup.nl`; empty: no mail), at most 10 mails a day, since they share Resend's quota with the sign-in links; later attempts only count. With `TOPSCOUT_ADMIN_URL` set, the mail has a button to the admin page. **Invite** sends the usual personal link and clears the request; **Dismiss** hides it, also when they try again. Requests are deleted 30 days after the last attempt (nightly, 04:55), and at most 200 are kept.
- **Leagues** (admin page): create one (you own it and are its first member), rename it, set its member limit (never below its members), close or open sign-ups, give it a new join code (the old link stops working; personal invites keep working), add or remove members (moving someone is remove + add; their account stays), or delete it (members keep their accounts, its open invites stop working). Members share nothing in v1.
- Being on the tailnet is the admin sign-in, so the admin forms only accept posts from the page itself (Origin check).
- **The live model and its shadow** (slice 6): live runs apply the fitted situation factors (`TOPSCOUT_PROJECTION_CALIBRATION`, default `situations-2024-25.json`; empty means plain v1). Each deadline's final hour also builds the shadow, v1 without them, as a `backtest` run (`TOPSCOUT_PROJECTION_SHADOW`, JSON overrides on the live parameters; empty turns it off). Score both after a round: `docker compose -f compose.prod.yaml exec -T worker-default topscout backtest live`.
- **The signal audit** (slice 6): `docker compose -f compose.prod.yaml exec -T worker-default topscout audit signals --since r8` prints a Markdown report on the injury and lineup sources (coverage, accuracy against who played, lineup timing, flip-flops); `--out` writes it to a file.
- **A parser fix is a version bump plus a reparse**, never SQL: `topscout reparse --source scorito.prices --since r8` (or an ISO date). It marks later v3 projection runs stale.
- **Owner alerts:** `topscout alerts list` shows open ones; `topscout alerts ack <#>` accepts one for now (it stays listed but stops failing the owner-alerts check, and alerts again if its text changes). Acknowledge the known lock-date conflict once; resolve the rest.
- **Scorito blocks the agent** (critical `agent_blocked`, one per host): the agent hit a Cloudflare challenge or block page and reports it to `/ingest/blocked`; it leaves that host alone 6 hours a time and keeps fetching from the others (`~/Library/Logs/TopScout/agent.log`, `state.json` key `blocked`). The next payload from that host resolves it. Each Scorito host also has its own staleness watch (`agent:sports-football.scorito.com`, `agent:footballmanager-query.scorito.com`), since one host can be blocked while another answers (2026-10-13 on: football.scorito.com blocked, the deadlines from platform.scorito.com still in). That one turned out to be a rename: Scorito moved `football.scorito.com/footballGeneric/v2.0/…` to `sports-football.scorito.com/v1/…` (same JSON) and blocks the old host for everyone; the agent uses the new host since 2026-10-16. A block on a host that works in your own browser is ours; one that blocks your browser too may be a move.
- `topscout parity` compares the ruleset with Scorito's game phases and rounds. It reports, it never edits the ruleset. Known and expected: the second-half lock (ruleset v4: round 22's deadline, 2027-02-12; Scorito's `gamePhase` 2027-02-05, which is no round's deadline).
- `topscout fetch fcupdate|blessuresenschorsingen|sportsgambler.list|odds.events` fetches a server-side source now; `topscout freshness` shows each source's age.
- **News page retention** (owner, 2026-12-09): news pages are stored whole (400–800 kB each) and were about 80% of the database's growth, ~300 MB a week. Every night at 05:10 `prune_news_pages` empties the body of each news listing and article page not seen for 30 days (`news.KEEP_PAGES_DAYS`) and sets `raw_payload.pruned_at`; the row, its hashes, the article and its claims stay. Kept whole: the golden set's articles (`topscout news eval` reads them) and the current page of an article not read yet. A pruned page is skipped by reparse and by re-extraction, so a new prompt re-reads only the last 30 days; the same page fetched again gets its body back. Freed space is reused by Postgres, not given back to the disk (that would take a `VACUUM FULL raw_payload`, which locks the table); the pre-deploy dump shrinks at once.
- **Paused sources** (`TOPSCOUT_PAUSED_SOURCES`, default `fcupdate`): not fetched, no stale alert, and the live model and the availability alerts ignore their old statements, since a list nobody reads can't take a player off it. Backtests and `audit signals` still read them. Pausing makes no "weer fit" news. fcupdate.nl has shown a Cloudflare bot check to every client (the box, a home IP, a headless browser) since 2026-11-17; a person's browser still gets through, so we leave it alone. `topscout fetch fcupdate` still works by hand, to see whether it answers again; to read it again, set `TOPSCOUT_PAUSED_SOURCES=` in `.env` and `docker compose -f compose.prod.yaml up -d`.
- **FotMob expected goals** (ideas 8 and 9, docs/backtest.md). Every 30 minutes the box reads each season's FotMob match list (the newest season's every 6 hours, older ones once) and fetches each finished match 3 hours after kickoff and again 2 days later, at most 20 a run, newest first, so on its own a fresh box would take about 17 hours to backfill 2024-25 to now; `topscout fetch fotmob` runs the same plan to the end at once (about 25 minutes from empty; on the box: `docker compose -f compose.prod.yaml exec -T worker-default topscout fetch fotmob`). The match-of-the-week pick reads each fixture's xG (`PICK_XG_WEIGHT`), so without it the pick falls back to goals alone. Players FotMob names that match none of ours keep `appearance_xg.player_id` empty; a parser fix and `topscout reparse --source fotmob.match` retry them. `topscout backtest xg-coverage` shows the share matched per season.
- **Deadline hour.** The agent wakes every 5 minutes and fetches only what is due: in the last 2 h the calendar, kickoffs and availability every 30 min, and from 60 minutes before every kickoff of the next round and the round being played that match's lineups every run (5 min), until Scorito shows both (about 40–48 min ahead; some 35 requests a round). The box polls sportsgambler (kickoffs weeks ahead, predicted lineups, confirmed lineups with the bench about an hour before kickoff) every 10 min near any kickoff, every 2 h otherwise.
- **Moved matches.** A Scorito deadline move is recorded (`round_deadline_change`) and sent once as a notice. If sportsgambler moves a round's first match while Scorito's deadline stays put, a `deadline_suspect` warning stays open until they agree. A match played weeks late is followed by the agent until it has been played.
- `legacy-import --replace` now refuses: ingest has claimed the imported rows (they keep their `legacy_id`).

## Projections (slice 4)

- **Live runs build themselves.** The `default` worker checks every 10 minutes (a quiet check costs ~12 ms: a change token first, the full read only when data moved): a new run
  when what the model reads has changed (market, results, availability, lineups; odds only
  for the `odds` variant), and one run in the hour before each deadline even if nothing
  changed. A run covers the next round to the end of its half-season. Runs are never
  edited; a reparse marks later ones stale. The admin page shows the latest run and the
  gate results.
- **By hand:** `topscout projections` (add `--force` to build even when nothing changed).
- **Model variant:** `TOPSCOUT_PROJECTION_VARIANT` (default `fixture`, the one that passed
  the gate). Changing it without a new gate run is a decision for the owner.
- **The gate** (`docs/backtest.md`): `topscout backtest reproduce` (Laravel's recorded
  metric), `topscout backtest gate --variant fixture` (v3 against Laravel run 12 on the
  identical folds, about a minute). In production:
  `docker compose -f compose.prod.yaml exec worker-default topscout backtest gate`.
- **Size:** a live run is about 1.4 MB (about 4,900 rows). Several a day in a match week
  add up; see the design-doc note on retention.
- **Retention** (owner, 2026-09-23): a daily task deletes live runs older than 14 days,
  except the latest, the last run before each deadline, and any a backtest fold uses.
- **History from Scorito.** Finished seasons are still served (all but availability, 404
  for past rounds). `topscout backfill --market-id 271 --event-id 711` fetches 2024-25
  once from this laptop into the local database (about 450 paced requests, 25 minutes);
  `--to server --replay` then uploads those same payloads to production through
  `/ingest` with the agent's token, so Scorito is asked once. Done 2026-09-23 for
  2024-25 (market 271, event 711) and 2025-26 (291, 746): Scorito's contracts replaced
  the legacy listings, and every legacy row was claimed. Dump production first
  (`deploy/backup.sh`).
- **Owner's lineup dry run** (until the slice-5 sync): the 18 names, one per line, piped
  into production:
  `ssh topscout 'cd /srv/topscout && docker compose -f compose.prod.yaml exec -T worker-default topscout lineup --squad -' < squad.txt`
  prints the engine's XI, bench and captain from the latest run, with availability and
  lineup notes. It stores nothing.

## The co-coach (slice 5)

What runs: the web app at `/` (served by the API from the same image), magic-link
sign-in, team sync, a recommendation per team after every projection run (`solve`
worker), round scoring (hourly), and Telegram alerts from the `alerts` worker: the
nudge on deadline day, the T-30 final call, availability changes of your players,
deadline moves, the captain alert, the advice-changed alert, and the owner's ops alerts. healthchecks.io stays the
dead-man switch.

**The captain alert** (2026-10-19). Scorito lets a user change the captain after the
deadline, until his own match kicks off. As soon as a confirmed lineup of the captain's
match is parsed (sportsgambler's from the box or Scorito's from the agent, whichever
comes first) and that match hasn't kicked off, each user whose captain plays in it gets
one message: "✅ Kapitein X staat in de basis", or "⚠️ Kapitein X speelt niet (op de
bank / niet in de selectie, or niet in de basis when the lineup lists no bench). Wissel je
kapitein vóór HH:MM!" with the best one or two of
their XI whose match hasn't started (`notify/captain.py`). The captain checked is the one
of the user's own lineup: entered in TopScout ("Jouw opstelling", whenever) or synced
after the deadline, the newer of the two; else TopScout's advised captain. The message
says which. A lineup that only shows after kickoff sends nothing (a message
still unsent at kickoff is cancelled `too_late`). Switch: *Speelt je kapitein?* in
Instellingen (on by default). To see what went out in a round, on the box
(`ssh topscout`, `cd /srv/topscout`):
`docker compose -f compose.prod.yaml exec -T db psql -U topscout -c "select key, due_at, sent_at, cancel_reason from notification where kind = 'captain' order by id desc limit 20"`

**The advice-changed alert** (2026-11-21). When the advice a user last had for the next
round (the last nudge or advice-changed message, or the Week page when they looked
later) changes materially (XI, captain or match-of-the-week score), one message
"🔁 Advies gewijzigd" with Erin / Eruit and why, 20 minutes after the new advice
(`notify.plan.plan_advice_changes`). Cancel reasons: `superseded` (newer advice came;
it gets its own row), `seen` (the Week page showed it), `unchanged` (it went back).
Nothing is planned within 45 minutes of the deadline: the T-30 alert then shows the
change under "Advies gewijzigd". The nudge stores the advice it showed in its context
(`advice_id`); older nudges are matched by time. Switch: *Advies gewijzigd* in
Instellingen (on by default). On the box:
`docker compose -f compose.prod.yaml exec -T db psql -U topscout -c "select key, due_at, sent_at, cancel_reason from notification where kind = 'advice' order by id desc limit 20"`

### One-time setup (owner): credentials

**0. GitHub token scope** (so CI changes can be pushed from this Mac):
`gh auth refresh -h github.com -s workflow`, then push the waiting commit
(`git push`).

**1. Resend (magic-link email).**
1. Create an account at resend.com, then *Domains → Add domain*: `topscout.keyup.nl`,
   region **EU (Ireland)**.
2. Add the DNS records Resend shows at your DNS host for keyup.nl. They look like this;
   copy the exact values from Resend:
   - `MX  send.topscout.keyup.nl  → feedback-smtp.eu-west-1.amazonses.com` (priority 10)
   - `TXT send.topscout.keyup.nl  → "v=spf1 include:amazonses.com ~all"`
   - `TXT resend._domainkey.topscout.keyup.nl → "p=MIGf..."` (DKIM)
   - Recommended: `TXT _dmarc.topscout.keyup.nl → "v=DMARC1; p=none;"`
3. Wait for *Verified*. Then *API Keys → Create*: permission **Sending access**, domain
   `topscout.keyup.nl`.
4. On the box, in `/srv/topscout/.env`:
   ```
   TOPSCOUT_RESEND_API_KEY=re_...
   TOPSCOUT_MAIL_FROM=TopScout <inloggen@topscout.keyup.nl>
   ```

**2. Telegram bot.**
1. In Telegram, open @BotFather: `/newbot`, name `TopScout`, and a username ending in
   `bot` (for example `TopScoutKeyUpBot`). BotFather replies with the token.
2. Still with BotFather: `/setcommands`, pick the bot, and send:
   ```
   advies - Het advies voor deze ronde
   stop - Ontkoppel deze chat
   ```
3. In `/srv/topscout/.env` (make the secret on the box with `openssl rand -hex 32`):
   ```
   TOPSCOUT_TELEGRAM_BOT_TOKEN=123456:ABC...
   TOPSCOUT_TELEGRAM_BOT_USERNAME=TopScoutKeyUpBot
   TOPSCOUT_TELEGRAM_WEBHOOK_SECRET=<64 hex characters>
   ```
4. Restart and register the webhook:
   ```
   cd /srv/topscout
   docker compose -f compose.prod.yaml up -d
   docker compose -f compose.prod.yaml exec api topscout telegram set-webhook
   ```
   It prints `{"ok": true, ...}`. Telegram now posts to
   `https://topscout.keyup.nl/telegram/webhook` with the secret header; anything
   without it gets a 401.

### One-time setup (owner): you as the first user

```
cd /srv/topscout
docker compose -f compose.prod.yaml exec api topscout user create --email <you> --owner --name Kevin
docker compose -f compose.prod.yaml exec api topscout league create --name "<league name>"
```
The second command prints the invite link (`https://topscout.keyup.nl/join/<code>`).
Seed your squad (Laravel squad 27) from the Mac, so the loop runs before the
bookmarklet is ever used:
```
ssh topscout 'cd /srv/topscout && docker compose -f compose.prod.yaml exec -T api topscout team seed --email <you> --squad -' < ~/Library/Application\ Support/TopScout/owner-squad.txt
```
Then sign in at https://topscout.keyup.nl. Under *Instellingen*: link Telegram, and
drag the *TopScout sync* bookmarklet to the bookmarks bar.

### Day to day

- **Invites, users and leagues:** on the admin page (see below). From the shell:
  `topscout league list | close --id N | open --id N | new-code --id N`,
  `topscout user list | disable --email X | enable --email X`.
  A friend opens a join link or a personal invite, picks their 18 (or syncs from
  scorito.com), and links Telegram. `docs/how-to-start.md` is their page.
- **What went out:** the `notification` table holds every message with its key, due
  time, sent or cancelled time and the reason (`deadline_moved`, `too_late`, `stale`,
  `switched_off`, `blocked`, `resolved`). A moved deadline shows as a cancelled `final:`
  row and a new one under the new deadline. `switched_off`: the user turned that alert
  off in Instellingen after it was planned (reminders are planned up to 8 days ahead).
  Each kind's switch and how long it stays worth sending are in `notify/kinds.py`; a
  new kind starts there.
- **Recommendations** are rebuilt after every projection run and hourly as a safety net
  (`recommend_all`); in the last two hours before a deadline a parsed lineup refreshes
  the projections at once.
- **Sync uploads** are kept in `team_sync` with any error; a parser fix can re-apply
  them.
- **The web client** is generated from the API: after an API change run
  `uv run topscout openapi --out web/openapi.json && (cd web && npm run api-types)`. A
  Python test fails while the committed spec is stale.
- **Local development:** `docker compose up -d db`, then start `api-dev` and `web-dev`
  (`.claude/launch.json`: the API with `TOPSCOUT_COOKIE_SECURE=false` on :8000, Vite on
  :5173 proxying `/api`). Without a Resend key the magic link is printed in the API log.

## The news layer (slice 7)

Design: `docs/designs/news-layer.md`. Club-close outlets are read by Claude into quoted,
code-checked claims, shown as Opstellingsnieuws and scored per source; trusted sources
can send the captain early warning. No claim changes a start chance or the advice.

**Settings** (in the box's `.env`; `docker compose -f compose.prod.yaml up -d` applies them):

| Setting | Default | What |
|---|---|---|
| `TOPSCOUT_NEWS_ENABLED` | `false` | The master switch (R6). Off: no news fetching, extraction or warnings, and no feed: the week page is exactly as before. |
| `TOPSCOUT_NEWS_FEED` | `owner` | Who sees the feed, the early warning and its setting: `owner` (you alone, while articles are collected and the golden set is labelled) or `everyone`. |
| `TOPSCOUT_ANTHROPIC_API_KEY` | empty | The LLM key, on the box only (never in CI). On with no key: articles are fetched and stored, extraction waits (`waiting_key`) and an info alert says so. |
| `TOPSCOUT_NEWS_MODEL` | `claude-haiku-5-5` | The cheapest model that passes the golden set (owner, 2026-10-20). A new model needs a new eval. |
| `TOPSCOUT_NEWS_MONTHLY_CAP_USD` | `5.0` | Spend per calendar month (UTC), live and eval calls alike: an alert at 80%, extraction stops at 100% (`waiting_budget`) until the month turns or the cap is raised; then the last 5 days' waiting articles are read, newest first. |
| `TOPSCOUT_NEWS_EVAL_BAR` | `0.9` | The golden set's precision bar; a wrong-player claim fails the eval whatever the precision. |
| `TOPSCOUT_NEWS_TRUST_MIN_CLAIMS`, `_MIN_GAIN` | `5`, `2.0` | When the rule proposes trust (per window: informative claims, gain over the baseline). Proposals only: you accept them in the News tab. |

**The worker.** `worker-news` serves the `news` queue (concurrency 1): every 5 minutes it
discovers due sources (each at its interval, two-thirds of it in the 48 hours before a
deadline and on match days), fetches due articles (at discovery and once more 6 hours
later) through the URL guard (https, the source's own hosts, public addresses only, at
most 3 checked redirects, 5 MB), at most one request per host every 3 seconds, after
robots.txt (cached 24 hours; a disallow pauses the source with an info alert), then
reads up to 20 new article versions. `docker compose -f compose.prod.yaml logs -f worker-news`.

**The eval gate.** Live extraction runs only while the latest `news_eval_run` for the
current prompt version, model and golden labels passed. The labels ship in the package
(`topscout/src/topscout/ingest/news_golden/labels.json`), keyed by the stored article
version's content hash; the article texts are read from `raw_payload` on the box, so the
eval runs there:

```
docker compose -f compose.prod.yaml exec -T worker-news topscout news eval > news-eval-$(date +%F).md
```

It prints the report (keep it in `docs/news-eval/` as history). Its calls are
cached like live ones, so live extraction of the same texts costs nothing more. Changing
the prompt (`news_llm.PROMPT_VERSION`), the model or the labels closes the gate until a
new eval passes.

- `topscout news status`: switch, feed, key, model, prompt, labels, the eval, the month's
  spend and what blocks extraction.
- `topscout news reextract`: the articles a previous prompt or model read, with a cost
  estimate; `--yes` reads them again (on the box, behind the same gate and cap). A
  reparse (`topscout reparse --source news`) never calls the LLM: it replays the stored
  pages and reuses the cached readings.
- **Sources** are added and tuned in the admin's News tab: saved off, "Test discovery",
  then Resume. The terms of a site are checked by hand when it is added; robots.txt
  automatically.
- **Alerts:** `news_extract` (3 failed readings in an hour, or one source's last 3),
  `news_budget`, `news_key`, `news_robots`, and the `stale` watch `news` (no news payload
  for 6 hours: warning; 24 hours: critical) while the switch is on and a source collects.
- **Off in a hurry:** `TOPSCOUT_NEWS_ENABLED=false` and `up -d`. Nothing else changes.
- **Switching on (owner)**, in this order: the key and the switch in `.env` with
  `TOPSCOUT_NEWS_FEED=owner`; add sources and enable them; after a few days of collected
  posts, the golden labels are drafted from stored versions and reviewed; run the eval;
  extraction opens; set `TOPSCOUT_NEWS_FEED=everyone` when the feed is ready for friends.

