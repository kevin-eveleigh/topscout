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
    queue_lag_max_s: int = 300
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
    # Admin pages answer only on these hosts (the Tailscale name; Caddy blocks /admin).
    admin_hosts: str = "localhost,127.0.0.1,testserver,.ts.net"
    # Server-side sources (worker scheduler). Off in tests: they must never hit the network.
    fetch_sources: bool = True
    # The odds API key comes from the owner.
    odds_api_key: str = ""
    odds_quotes_enabled: bool = False

    # --- projections (slice 4) ---
    # The model variant live runs use: base | fixture | odds (the gate decides).
    projection_variant: str = "fixture"

    @property
    def libpq_url(self) -> str:
        """The same URL without the SQLAlchemy driver suffix, for psycopg and Procrastinate."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@cache
def settings() -> Settings:
    return Settings()
