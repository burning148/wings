"""12-Factor application settings for Wings composition root."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from wings.model_gateway import ModelGatewaySettings
from wings.model_gateway.config import DEFAULT_ARK_BASE_URL

AppEnv = Literal["local", "demo", "staging", "production"]

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
DEFAULT_FRONTEND_DIST_DIR = Path(__file__).resolve().parents[4] / "frontend" / "dist"
DEFAULT_DEV_SESSION_SECRET = "wings-local-dev-session-secret-change-in-prod"


class AppSettings(BaseSettings):
    """Runtime settings loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=(str(DEFAULT_CONFIG_DIR.parent / ".env"), ".env"),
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
    session_secret: SecretStr = Field(
        default=SecretStr(DEFAULT_DEV_SESSION_SECRET)
    )
    session_ttl_hours: int = Field(default=24, ge=1, le=720)
    allow_sandbox_reset: bool = False

    config_dir: Path = DEFAULT_CONFIG_DIR
    frontend_dist_dir: Path | None = DEFAULT_FRONTEND_DIST_DIR

    # Multi-model provider settings (ADR-0002, all keys SecretStr)
    ark_api_key: SecretStr | None = None
    ark_base_url: str = DEFAULT_ARK_BASE_URL
    ark_proxy_url: str | None = None
    ark_model_override: str | None = None

    gemini_api_key: SecretStr | None = None
    gemini_base_url: str | None = None
    gemini_proxy_url: str | None = None

    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    openai_proxy_url: str | None = None

    anthropic_api_key: SecretStr | None = None
    anthropic_base_url: str | None = None
    anthropic_proxy_url: str | None = None

    deepseek_api_key: SecretStr | None = None
    deepseek_base_url: str | None = None
    deepseek_proxy_url: str | None = None

    allow_single_provider_degraded: bool = False
    use_fake_provider: bool = Field(
        default=False,
        validation_alias=AliasChoices(
            "use_fake_provider",
            "USE_FAKE_PROVIDER",
            "WINGS_USE_FAKE_PROVIDER",
        ),
    )

    # Global LLM budget fuses (CNY)
    daily_llm_budget_cny: Decimal = Field(default=Decimal("20.00"), gt=Decimal("0"))
    monthly_llm_budget_cny: Decimal = Field(default=Decimal("300.00"), gt=Decimal("0"))

    # Optional OTel OTLP HTTP endpoint (e.g. http://phoenix:6006); disabled by default
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator(
        "demo_access_token",
        "ark_api_key",
        "ark_proxy_url",
        "ark_model_override",
        "gemini_api_key",
        "gemini_base_url",
        "gemini_proxy_url",
        "openai_api_key",
        "openai_base_url",
        "openai_proxy_url",
        "anthropic_api_key",
        "anthropic_base_url",
        "anthropic_proxy_url",
        "deepseek_api_key",
        "deepseek_base_url",
        "deepseek_proxy_url",
        "otel_exporter_otlp_endpoint",
        mode="before",
    )
    @classmethod
    def _empty_secret_or_str_as_none(cls, value: Any) -> Any:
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

    @property
    def effective_session_secret(self) -> str:
        """Resolved HMAC key for signing StaffAccount session cookies."""
        raw = self.session_secret.get_secret_value().strip()
        return raw or DEFAULT_DEV_SESSION_SECRET

    def to_model_gateway_settings(self) -> ModelGatewaySettings:
        """Build ModelGatewaySettings from AppSettings without exposing raw secret values."""
        return ModelGatewaySettings(
            config_dir=self.config_dir,
            ark_api_key=self.ark_api_key,
            ark_base_url=self.ark_base_url,
            ark_proxy_url=self.ark_proxy_url,
            ark_model_override=self.ark_model_override,
            gemini_api_key=self.gemini_api_key,
            gemini_base_url=self.gemini_base_url,
            gemini_proxy_url=self.gemini_proxy_url,
            openai_api_key=self.openai_api_key,
            openai_base_url=self.openai_base_url,
            openai_proxy_url=self.openai_proxy_url,
            anthropic_api_key=self.anthropic_api_key,
            anthropic_base_url=self.anthropic_base_url,
            anthropic_proxy_url=self.anthropic_proxy_url,
            deepseek_api_key=self.deepseek_api_key,
            deepseek_base_url=self.deepseek_base_url,
            deepseek_proxy_url=self.deepseek_proxy_url,
            allow_single_provider_degraded=self.allow_single_provider_degraded,
            use_fake_provider=self.use_fake_provider,
            daily_llm_budget_cny=self.daily_llm_budget_cny,
            monthly_llm_budget_cny=self.monthly_llm_budget_cny,
        )
