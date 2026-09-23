# TopScout runbook

How the production box is set up, deployed, watched and restored. Everything in `deploy/`
and `compose.prod.yaml` was rehearsed locally on 2026-09-23: a good deploy, a broken
deploy that rolled itself back, the heartbeat reaching `/healthz`, and a restore drill
on the real imported history.

## One-time setup

These need the owner: accounts, payment and DNS.

1. **GitHub.** Create the private repo `kevin-eveleigh/topscout` and push `main`. CI then
   runs lint, import contracts and tests on every push, and on `main` builds the image to
   `ghcr.io/kevin-eveleigh/topscout:<sha>` for amd64 and arm64.
2. **VPS.** EU region, 3–4 vCPU, 4–8 GB RAM (spike measurements: a phase solve peaks at
   about 0.5 GB, a draft session at 0.8 GB). Debian or Ubuntu LTS with Docker Engine and
   the Compose plugin. Create a `deploy` user in the `docker` group, SSH key login only,
   and open ports 22, 80 and 443.
3. **Folder.** On the box: `/srv/topscout/` owned by `deploy`, with `deploy/` inside. CI
   copies `compose.prod.yaml`, `Caddyfile` and `deploy/*.sh` there on every deploy.
4. **Secrets**, in `/srv/topscout/.env` (mode 600, never in git):

   ```
   POSTGRES_PASSWORD=<long random>
   TOPSCOUT_DOMAIN=topscout.keyup.nl
   TOPSCOUT_HEALTHCHECKS_PING_URL=https://hc-ping.com/<uuid>
   ```

5. **DNS.** An A (and AAAA) record `topscout.keyup.nl` → the VPS. Caddy gets the TLS
   certificate by itself on first start.
6. **Dead-man switch** (D5). A healthchecks.io check with a 5-minute period and 10-minute
   grace. Its ping URL goes in `.env`. The heartbeat runs on the `alerts` worker, so the
   owner hears about it if the alerts worker stops, not just the API.
7. **Registry access.** If the image stays private, `docker login ghcr.io` on the box with
   a read-only package token.
8. **Turn on deploys.** Repository variable `DEPLOY_ENABLED=true`, secrets `VPS_HOST`,
   `VPS_USER` (`deploy`) and `VPS_SSH_KEY` (a key authorised only for `deploy`), and a
   GitHub environment `production`.
9. **Legacy history.** Once, from the laptop: open an SSH tunnel to the box's Postgres,
   then run `topscout legacy-import` and `topscout leakage-audit` against it.

## Deploying

Every push to `main` that passes CI deploys itself: `deploy/deploy.sh <sha>` pulls the
image, runs `migrate` to completion, starts the API and the three workers, and waits up
to 90 s for the API's health check.

- **If it isn't healthy**, it redeploys the previous tag (`.deployed-tag`) and fails the job.
- **Migrations only ever expand** (D16). CI blocks any revision that drops, renames or
  retypes unless it is marked `Contract:`. So the previous image always runs against the
  newer schema; its `migrate` step sees the database is ahead and does nothing.
- **Manual deploy or rollback:** `ssh deploy@<box> /srv/topscout/deploy/deploy.sh <sha>`.

## Watching

- `https://topscout.keyup.nl/healthz` checks the database and the oldest waiting job per
  queue (it degrades past 300 s). It also reports the heartbeat's age without judging it:
  healthchecks.io owns that alarm.
- `docker compose -f compose.prod.yaml logs -f worker-alerts` (or `api`, `worker-solve`, …).
- Every service restarts itself (`restart: unless-stopped`).

## Backups

- **Nightly**, from the `deploy` user's crontab:

  ```
  15 3 * * * cd /srv/topscout && ./deploy/backup.sh >> backups/backup.log 2>&1
  ```

  It writes `backups/topscout-<time>.dump` (a week is kept on the box).
- **Off-box copy (still to choose).** With `RESTIC_REPOSITORY` and `RESTIC_PASSWORD` in
  the crontab environment, restic copies each dump off the box and keeps 30 daily and 12
  weekly copies. Until a target is chosen (Hetzner Storage Box, Backblaze B2 or any S3),
  the script warns that the backup is **not** off-box.
- **Restore drill:** `./deploy/restore-drill.sh backups/<dump>` restores into a throwaway
  database and prints the revision and row counts. Run it once after setup, and after
  any change to the backup.
