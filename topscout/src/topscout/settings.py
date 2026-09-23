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

    @property
    def libpq_url(self) -> str:
        """The same URL without the SQLAlchemy driver suffix, for psycopg and Procrastinate."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://", 1)


@cache
def settings() -> Settings:
    return Settings()
