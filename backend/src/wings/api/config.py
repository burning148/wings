"""Wings 组合根的 12-Factor 应用配置。"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from wings.model_gateway import ModelGatewaySettings, ProviderName
from wings.model_gateway.config import DEFAULT_ARK_BASE_URL
from wings.platform.rate_limit import (
    DEFAULT_EVENT_INGEST_MAX_REQUESTS,
    DEFAULT_EVENT_INGEST_WINDOW_SECONDS,
    DEFAULT_LOGIN_ACCOUNT_MAX_ATTEMPTS,
    DEFAULT_LOGIN_IP_MAX_ATTEMPTS,
    DEFAULT_LOGIN_WINDOW_SECONDS,
    DEFAULT_STAFF_MESSAGE_MAX_REQUESTS,
    DEFAULT_STAFF_MESSAGE_WINDOW_SECONDS,
    DEFAULT_STAFF_UPLOAD_MAX_REQUESTS,
    DEFAULT_STAFF_UPLOAD_WINDOW_SECONDS,
    RateLimitPolicies,
    RateLimitRule,
)
from wings.shared import ConfigurationError

AppEnv = Literal["local", "demo", "staging", "production"]
AppRole = Literal["all", "web", "worker"]

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
DEFAULT_FRONTEND_DIST_DIR = Path(__file__).resolve().parents[4] / "frontend" / "dist"
DEFAULT_DEV_SESSION_SECRET = "wings-local-dev-session-secret-change-in-prod"
LISTEN_CONNECTIONS_PER_WORKER = 1


class AppSettings(BaseSettings):
    """从环境变量加载的运行时配置。"""

    model_config = SettingsConfigDict(
        env_file=(str(DEFAULT_CONFIG_DIR.parent / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnv = "local"
    app_role: AppRole = "all"
    app_version: str = "0.1.0"
    app_host: str = "0.0.0.0"
    app_port: int = 8000
    app_workers: int = 1

    database_url: str = Field(
        default="postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo"
    )
    # 独立 LISTEN/NOTIFY 直连或会话级 DSN 预留（兼容未来 PgBouncer 事务池）
    listen_database_url: str | None = None
    # 每 Worker 数据库连接池参数与实例最大连接数基线（ADR-0016）
    db_pool_size: int = 6
    db_max_overflow: int = 4
    checkpointer_pool_max_size: int = 4
    db_max_connections: int = 200
    # 跨 Worker 运行态协调与过载背压参数（ADR-0016）
    max_concurrent_runs_per_staff: int = Field(default=3, ge=1, le=50)
    max_active_sse_per_worker: int = Field(default=64, ge=1, le=2000)
    # 单库 PostgreSQL 三道可配置轻量频次限流与预留上传槽位（ADR-0017；设为 0 可关闭对应限流）
    rate_limit_trust_proxy_headers: bool = False
    rate_limit_login_ip_max_attempts: int = Field(default=DEFAULT_LOGIN_IP_MAX_ATTEMPTS, ge=0)
    rate_limit_login_account_max_attempts: int = Field(
        default=DEFAULT_LOGIN_ACCOUNT_MAX_ATTEMPTS,
        ge=0,
    )
    rate_limit_login_window_seconds: int = Field(default=DEFAULT_LOGIN_WINDOW_SECONDS, ge=0)
    rate_limit_event_ingest_max_requests: int = Field(
        default=DEFAULT_EVENT_INGEST_MAX_REQUESTS,
        ge=0,
    )
    rate_limit_event_ingest_window_seconds: int = Field(
        default=DEFAULT_EVENT_INGEST_WINDOW_SECONDS,
        ge=0,
    )
    rate_limit_staff_message_max_requests: int = Field(
        default=DEFAULT_STAFF_MESSAGE_MAX_REQUESTS,
        ge=0,
    )
    rate_limit_staff_message_window_seconds: int = Field(
        default=DEFAULT_STAFF_MESSAGE_WINDOW_SECONDS,
        ge=0,
    )
    # Phase 3 预留：附件上传限流策略槽位
    rate_limit_staff_upload_max_requests: int = Field(
        default=DEFAULT_STAFF_UPLOAD_MAX_REQUESTS,
        ge=0,
    )
    rate_limit_staff_upload_window_seconds: int = Field(
        default=DEFAULT_STAFF_UPLOAD_WINDOW_SECONDS,
        ge=0,
    )
    rate_limit_buckets_retention_hours: float = Field(default=1.0, ge=0.0)
    run_reserved_ttl_seconds: float = Field(default=30.0, gt=0.0, le=300.0)
    run_delta_flush_interval_ms: int = Field(default=200, ge=20, le=5000)
    run_delta_flush_min_chars: int = Field(default=128, ge=1, le=4096)
    run_heartbeat_interval_seconds: float = Field(default=10.0, gt=0.5, le=120.0)
    run_heartbeat_timeout_seconds: float = Field(default=45.0, gt=1.0, le=600.0)
    run_drain_grace_seconds: float = Field(default=25.0, ge=0.0, le=120.0)
    run_orphan_sweep_interval_seconds: float = Field(default=15.0, gt=0.1, le=300.0)
    run_stream_events_retention_hours: float = Field(default=24.0, gt=0.0, le=720.0)
    run_leases_retention_days: int = Field(default=7, ge=0)
    completed_jobs_retention_days: int = Field(default=7, ge=0)
    dead_letter_jobs_retention_days: int = Field(default=30, ge=0)
    checkpoints_retention_days: int = Field(default=7, ge=0)
    events_delete_batch_size: int = Field(default=5000, ge=1, le=50000)
    ttl_cleanup_interval_seconds: float = Field(default=3600.0, gt=0.0)
    run_stop_wait_timeout_seconds: float = Field(default=10.0, gt=0.05, le=120.0)
    listen_poll_interval_seconds: float = Field(default=0.5, gt=0.05, le=10.0)
    # Phase 3 预留开关：默认关闭，不阻塞 postgres:16-alpine 就绪探针
    require_pgvector: bool = False
    # 后台作业队列、单活周期调度与 CPU 子进程池配置（ADR-0016）
    job_poll_interval_seconds: float = Field(default=0.5, gt=0.0)
    job_lease_seconds: float = Field(default=60.0, gt=0.0)
    job_heartbeat_interval_seconds: float = Field(default=15.0, gt=0.0)
    job_max_attempts: int = Field(default=3, ge=1)
    job_backoff_base_seconds: float = Field(default=5.0, ge=0.0)
    job_backoff_max_seconds: float = Field(default=300.0, ge=0.0)
    job_worker_concurrency: int = Field(default=4, ge=1)
    job_cpu_pool_max_workers: int = Field(default=2, ge=1)
    job_shutdown_grace_seconds: float = Field(default=25.0, ge=0.0)
    scheduler_poll_interval_seconds: float = Field(default=5.0, gt=0.0)
    demo_access_token: SecretStr | None = None
    session_secret: SecretStr = Field(
        default=SecretStr(DEFAULT_DEV_SESSION_SECRET)
    )
    session_ttl_hours: int = Field(default=24, ge=1, le=720)
    allow_sandbox_reset: bool = False

    config_dir: Path = DEFAULT_CONFIG_DIR
    frontend_dist_dir: Path | None = DEFAULT_FRONTEND_DIST_DIR

    # 多模型供应商配置（ADR-0002，所有密钥均使用 SecretStr）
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

    # 全局 LLM 粗粒度预算安全阀阈值（单位：CNY；设为 0 关闭对应维度）
    daily_llm_budget_cny: Decimal = Field(default=Decimal("200.00"), ge=Decimal("0"))
    monthly_llm_budget_cny: Decimal = Field(default=Decimal("3000.00"), ge=Decimal("0"))

    # 供应商健康熔断器配置（ADR-0017）
    provider_circuit_failure_threshold: int = Field(default=3, ge=1)
    provider_circuit_cooldown_seconds: float = Field(default=60.0, gt=0.0)
    provider_circuit_half_open_max_probes: int = Field(default=1, ge=1)

    # Phase 3 预留：Embedding 与视觉模型配置槽位（ADR-0014 / ADR-0015）
    embedding_model_provider: ProviderName | None = None
    embedding_model_id: str | None = None
    vision_model_provider: ProviderName | None = None
    vision_model_id: str | None = None

    # 可选的 OTel OTLP HTTP 上报端点（如 http://phoenix:6006）；默认禁用
    otel_exporter_otlp_endpoint: str | None = None

    @field_validator(
        "demo_access_token",
        "listen_database_url",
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
        """双门禁保护：要求 APP_ENV 为 local/demo 且 ALLOW_SANDBOX_RESET=true。"""
        return self.app_env in ("local", "demo") and self.allow_sandbox_reset

    @property
    def auth_required(self) -> bool:
        """是否已启用 DEMO_ACCESS_TOKEN 访问令牌校验。"""
        return self.demo_access_token is not None and bool(
            self.demo_access_token.get_secret_value().strip()
        )

    @property
    def effective_session_secret(self) -> str:
        """解析后的员工账号（StaffAccount）会话 Cookie HMAC 签名密钥。"""
        raw = self.session_secret.get_secret_value().strip()
        return raw or DEFAULT_DEV_SESSION_SECRET

    @property
    def effective_listen_database_url(self) -> str:
        """返回 LISTEN 专用直连 DSN；未配置时回退至业务 DATABASE_URL。"""
        return self.listen_database_url or self.database_url

    @property
    def connections_per_worker_peak(self) -> int:
        """单 Worker 数据库连接峰值：业务池 + 溢出 + Checkpointer 池 + 常驻 LISTEN。"""
        return (
            self.db_pool_size
            + self.db_max_overflow
            + self.checkpointer_pool_max_size
            + LISTEN_CONNECTIONS_PER_WORKER
        )

    @property
    def total_connection_budget(self) -> int:
        """按 APP_WORKERS 计算的多 Worker 合计峰值数据库连接预算。"""
        return self.app_workers * self.connections_per_worker_peak

    def validate_connection_pool_budget(self) -> int:
        """校验连接池参数合法性与总连接预算，超限或非法配置时抛出 ConfigurationError。"""
        invalid_details: dict[str, int] = {}
        if self.app_workers < 1:
            invalid_details["app_workers"] = self.app_workers
        if self.db_pool_size < 1:
            invalid_details["db_pool_size"] = self.db_pool_size
        if self.db_max_overflow < 0:
            invalid_details["db_max_overflow"] = self.db_max_overflow
        if self.checkpointer_pool_max_size < 1:
            invalid_details["checkpointer_pool_max_size"] = self.checkpointer_pool_max_size
        if self.db_max_connections < 1:
            invalid_details["db_max_connections"] = self.db_max_connections
        if invalid_details:
            raise ConfigurationError(
                f"Invalid database connection pool configuration: {invalid_details}",
                details=invalid_details,
            )

        total = self.total_connection_budget
        if total > self.db_max_connections:
            raise ConfigurationError(
                "Database connection pool budget exceeded: "
                f"app_workers={self.app_workers} * "
                f"peak_per_worker={self.connections_per_worker_peak} = {total} "
                f"> db_max_connections={self.db_max_connections}",
                details={
                    "app_workers": self.app_workers,
                    "db_pool_size": self.db_pool_size,
                    "db_max_overflow": self.db_max_overflow,
                    "checkpointer_pool_max_size": self.checkpointer_pool_max_size,
                    "listen_connections_per_worker": LISTEN_CONNECTIONS_PER_WORKER,
                    "connections_per_worker_peak": self.connections_per_worker_peak,
                    "total_connection_budget": total,
                    "db_max_connections": self.db_max_connections,
                },
            )
        return total

    def to_rate_limit_policies(self) -> RateLimitPolicies:
        """基于 AppSettings 构建三道频次限流与预留上传槽位的策略集合。"""
        return RateLimitPolicies(
            login_ip=RateLimitRule(
                limit=self.rate_limit_login_ip_max_attempts,
                window_seconds=self.rate_limit_login_window_seconds,
            ),
            login_account=RateLimitRule(
                limit=self.rate_limit_login_account_max_attempts,
                window_seconds=self.rate_limit_login_window_seconds,
            ),
            event_ingest=RateLimitRule(
                limit=self.rate_limit_event_ingest_max_requests,
                window_seconds=self.rate_limit_event_ingest_window_seconds,
            ),
            staff_message=RateLimitRule(
                limit=self.rate_limit_staff_message_max_requests,
                window_seconds=self.rate_limit_staff_message_window_seconds,
            ),
            staff_upload=RateLimitRule(
                limit=self.rate_limit_staff_upload_max_requests,
                window_seconds=self.rate_limit_staff_upload_window_seconds,
            ),
        )

    def to_model_gateway_settings(self) -> ModelGatewaySettings:
        """基于 AppSettings 构建 ModelGatewaySettings，且不暴露原始密钥明文。"""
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
            provider_circuit_failure_threshold=self.provider_circuit_failure_threshold,
            provider_circuit_cooldown_seconds=self.provider_circuit_cooldown_seconds,
            provider_circuit_half_open_max_probes=self.provider_circuit_half_open_max_probes,
            embedding_model_provider=self.embedding_model_provider,
            embedding_model_id=self.embedding_model_id,
            vision_model_provider=self.vision_model_provider,
            vision_model_id=self.vision_model_id,
        )
