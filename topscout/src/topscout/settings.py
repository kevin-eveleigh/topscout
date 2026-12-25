"""Runtime settings, from the environment (TOPSCOUT_* variables) or a local .env file."""

from __future__ import annotations

from functools import cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="TOPSCOUT_", env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://topscout:topscout@127.0.0.1:5433/topscout"
    # healthchecks.io ping URL for the dead-man switch (D5). Empty: heartbeats only log.
    healthchecks_ping_url: str = ""
    # /healthz reports unhealthy when the oldest waiting job in a queue is older than this.
    # The alerts worker's `watch_queues` opens an owner alert past the same wait.
    queue_lag_max_s: int = 300
    # A `doing` job counts as stalled (its worker died: a reboot, a deploy's SIGKILL) when
    # its worker hasn't beaten for this long (it beats every 10 s), or it has no worker
    # and started this long ago. `watch_queues` then fails it, or retries it once.
    stalled_job_after_s: int = 300
    heartbeat_cron: str = "*/5 * * * *"

    # --- ingest (slice 3) ---
    # A decompressed payload larger than this is refused (the largest Scorito one is ~0.5 MB).
    ingest_max_bytes: int = 8_000_000
    # Per token: a burst, then a steady rate. Bad credentials get a much smaller budget
    # per client address, so guessing tokens is slow.
    ingest_burst: int = 60
    ingest_per_second: float = 1.0
    auth_fail_burst: int = 10
    auth_fail_per_second: float = 0.1
    # healthchecks.io check pinged on accepted agent uploads (at most every 10 min):
    # it alerts the owner when the agent goes quiet for 2 days, even if this box is down.
    healthchecks_agent_ping_url: str = ""
    # healthchecks.io check for owner alerts: success while no ops_alert is open, /fail
    # with a summary when one is. Until Telegram (slice 5).
    healthchecks_alerts_ping_url: str = ""
    # The agent counts as stale after this long without an upload (Failure modes).
    agent_stale_after_s: int = 2 * 24 * 3600
    # Admin pages answer only on these hosts (the Tailscale name; public Caddy redirects
    # /admin there).
    admin_hosts: str = "localhost,127.0.0.1,testserver,.ts.net"
    # Server-side sources (worker scheduler). Off in tests: they must never hit the network.
    fetch_sources: bool = True
    # The odds API key comes from the owner.
    odds_api_key: str = ""
    odds_quotes_enabled: bool = False
    # Sources the box no longer reads, comma-separated: not fetched, no stale alert, and
    # the live model and the availability alerts ignore their old statements (a paused
    # list can't take a player off it). Backtests and the audit still read them. fcupdate:
    # a Cloudflare bot check for every client since 2026-11-17 (owner, 2026-11-18).
    paused_sources: str = "fcupdate"

    # --- projections (slice 4) ---
    # The model variant live runs use: base | fixture | odds (the gate decides).
    projection_variant: str = "fixture"
    # A candidate built beside the live run in each deadline's final hour, never shown or
    # read by the advice, scored with `topscout backtest live`. JSON model-parameter
    # overrides on the live parameters; empty turns it off. Since idea 7 went live: v1.
    projection_shadow: str = '{"calibration": ""}'
    # Fitted situation factors live runs apply (idea 7; owner, 2026-09-26: shipped on a
    # gate tie, v1 without them as the shadow). A file in projections/calibration/; "" off.
    projection_calibration: str = "situations-2024-25.json"

    # --- the co-coach (slice 5) ---
    # Where users reach the app; links in emails and Telegram point here.
    public_url: str = "https://topscout.keyup.nl"
    # Magic links go out through Resend. Without a key the link is only logged (dev).
    resend_api_key: str = ""
    mail_from: str = "TopScout <inloggen@topscout.keyup.nl>"
    # Reminders by email (next to Telegram), from the same verified domain.
    reminder_mail_from: str = "TopScout <herinneringen@topscout.keyup.nl>"
    # Who hears about a sign-in attempt by an address without an account (an access
    # request). Empty: no mail, the admin page still lists them.
    access_request_mail_to: str = "topscout@keyup.nl"
    # The admin page's tailnet address (Caddy redirects /admin there), for links in mail.
    admin_url: str = ""
    login_link_ttl_s: int = 15 * 60
    # A personal invite from the admin page waits in someone's inbox for days, not minutes.
    invite_link_ttl_s: int = 7 * 24 * 3600
    session_days: int = 90
    # Session cookies are Secure (HTTPS only) except in local development.
    cookie_secure: bool = True
    # Telegram: the bot token from BotFather, the bot's username (for t.me links) and the
    # secret Telegram echoes on every webhook call (D7). Empty token: nothing is sent.
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_webhook_secret: str = ""
    # The built web app (web/dist); empty: /app/web in the image, else the repo's web/dist.
    web_dir: str = ""
    # Per address, for the sign-in and import endpoints.
    auth_burst: int = 20
    auth_per_second: float = 0.2

    # --- the news layer (slice 7, docs/designs/news-layer.md) ---
    # The master switch (R6): off means no news fetching, extraction or warnings, and no
    # feed. On without a key: articles are fetched and stored, extraction waits.
    news_enabled: bool = False
    # Who sees the feed while the switch is on (owner, 2026-10-20): "owner" lets the box
    # collect articles for the golden set before friends see anything; "everyone" opens it.
    news_feed: str = "owner"
    # Anthropic, for reading articles into claims. The key lives in the box's .env only.
    anthropic_api_key: str = ""
    news_model: str = "claude-haiku-5-5"
    # Reading a team from Scorito app screenshots (owner, 2026-11-02); off without a key.
    screenshot_model: str = "claude-haiku-5-5"
    # Spend per calendar month (UTC), in US dollars: an alert at 80%, extraction stops at
    # 100% until the month turns or the cap is raised (owner, 2026-10-20: $5).
    news_monthly_cap_usd: float = 5.0
    # The golden set's precision bar a `topscout news eval` run must reach (R7, R17), with
    # no wrong-player claim at all (owner, 2026-10-20).
    news_eval_bar: float = 0.9
    # Trust thresholds (the measure is fixed, the numbers are the owner's): the minimum
    # informative claims per window and the gain over the baseline a source needs (owner,
    # 2026-10-20: 5 and +2). Unset: the News tab says "no criteria set" and the rule
    # proposes nothing (DR16).
    news_trust_min_claims: int | None = 5
    news_trust_min_gain: float | None = 2.0

    @property
    def paused(self) -> frozenset[str]:
        return frozenset(s.strip() for s in self.paused_sources.split(",") if s.strip())

    @property
    def libpq_url(self) -> str:
        """The same URL without the SQLAlchemy driver suffix, for psycopg and Procrastinate."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@cache
def settings() -> Settings:
    return Settings()
