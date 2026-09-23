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
| Deploys from CI: a deploy key authorised on the box, repo secrets, `DEPLOY_ENABLED` | open, see below |
| Nightly backup cron and an off-box target | open, see Backups |

**Turning on deploys from CI.**
1. Generate a key used only by CI:

   ```
   ssh-keygen -t ed25519 -N "" -C topscout-ci -f ~/.ssh/topscout_ci
   ```
2. Authorise it on the box by adding `~/.ssh/topscout_ci.pub` to `/home/ubuntu/.ssh/authorized_keys`, ideally prefixed with `no-port-forwarding,no-agent-forwarding,no-X11-forwarding `.
3. Give it to GitHub:

   ```
   gh secret set VPS_SSH_KEY < ~/.ssh/topscout_ci
   gh secret set VPS_HOST --body 57.131.155.216
   gh variable set DEPLOY_ENABLED --body true
   ```

The deploy job logs the box into GHCR with GitHub's own per-job token and logs out when it's done, so no long-lived registry credential ever lives on the box.

## Deploying

Every push to `main` that passes CI deploys itself: `deploy/deploy.sh <sha>` pulls the
image, runs `migrate` to completion, starts the API and the three workers, and waits up
to 90 s for the API's health check.

- **If it isn't healthy**, it redeploys the previous tag (`.deployed-tag`) and fails the job.
- **Migrations only ever expand** (D16). CI blocks any revision that drops, renames or
  retypes unless it is marked `Contract:`. So the previous image always runs against the
  newer schema; its `migrate` step sees the database is ahead and does nothing.
- **Manual deploy or rollback:** `ssh topscout /srv/topscout/deploy/deploy.sh <sha>`. The image must be on the box already, or a `docker login ghcr.io` must be in effect.

## Watching

- `https://topscout.keyup.nl/healthz` checks the database and the oldest waiting job per
  queue (it degrades past 300 s). It also reports the heartbeat's age without judging it:
  healthchecks.io owns that alarm.
- `docker compose -f compose.prod.yaml logs -f worker-alerts` (or `api`, `worker-solve`, …).
- Every service restarts itself (`restart: unless-stopped`).

## Backups

- **Nightly**, from the `ubuntu` user's crontab (not installed yet):

  ```
  15 3 * * * cd /srv/topscout && ./deploy/backup.sh >> backups/backup.log 2>&1
  ```

  It writes `backups/topscout-<time>.dump` (a week is kept on the box).
- **Off-box copy (still to choose).** With `RESTIC_REPOSITORY` and `RESTIC_PASSWORD` in
  the crontab environment, restic copies each dump off the box and keeps 30 daily and 12
  weekly copies. Until a target is chosen (Hetzner Storage Box, Backblaze B2 or any S3),
  the script warns that the backup is **not** off-box.
- **Restore drill:** `./deploy/restore-drill.sh backups/<dump>` restores into a throwaway
  database and prints the revision and row counts. Last run on production: 2026-09-23 (a 9.6 MB dump, revision 0002, all counts matching). Run it again after any change to the backup.
