"""12-Factor application settings for Wings composition root."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

AppEnv = Literal["local", "demo", "staging", "production"]

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
DEFAULT_FRONTEND_DIST_DIR = Path(__file__).resolve().parents[4] / "frontend" / "dist"


class AppSettings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnv = "local"
    app_version: str = "0.1.0"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_workers: int = 1

    database_url: str = Field(
        default="postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo"
    )
    demo_access_token: SecretStr | None = None
    allow_sandbox_reset: bool = False

    config_dir: Path = DEFAULT_CONFIG_DIR
    frontend_dist_dir: Path | None = DEFAULT_FRONTEND_DIST_DIR

    @field_validator("demo_access_token", mode="before")
    @classmethod
    def _empty_token_as_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("frontend_dist_dir", mode="before")
    @classmethod
    def _empty_path_as_none(cls, value: Any) -> Any:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @property
    def sandbox_reset_enabled(self) -> bool:
        """Dual-gate protection: requires APP_ENV in (local, demo) AND ALLOW_SANDBOX_RESET=true."""
        return self.app_env in ("local", "demo") and self.allow_sandbox_reset

    @property
    def auth_required(self) -> bool:
        """Whether DEMO_ACCESS_TOKEN authentication is active."""
        return self.demo_access_token is not None and bool(
            self.demo_access_token.get_secret_value().strip()
        )
