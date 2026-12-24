"""平台单库 PostgreSQL 轻量频次限流导出入口（ADR-0017）。"""

from wings.platform.rate_limit.limiter import (
    DEFAULT_EVENT_INGEST_MAX_REQUESTS,
    DEFAULT_EVENT_INGEST_WINDOW_SECONDS,
    DEFAULT_LOGIN_ACCOUNT_MAX_ATTEMPTS,
    DEFAULT_LOGIN_IP_MAX_ATTEMPTS,
    DEFAULT_LOGIN_WINDOW_SECONDS,
    DEFAULT_STAFF_MESSAGE_MAX_REQUESTS,
    DEFAULT_STAFF_MESSAGE_WINDOW_SECONDS,
    DEFAULT_STAFF_UPLOAD_MAX_REQUESTS,
    DEFAULT_STAFF_UPLOAD_WINDOW_SECONDS,
    ClockFn,
    RateLimitDecision,
    RateLimiter,
    RateLimitPolicies,
    RateLimitRule,
    default_utc_clock,
)
from wings.platform.rate_limit.models import PlatformRateLimitBucket

__all__ = [
    "DEFAULT_EVENT_INGEST_MAX_REQUESTS",
    "DEFAULT_EVENT_INGEST_WINDOW_SECONDS",
    "DEFAULT_LOGIN_ACCOUNT_MAX_ATTEMPTS",
    "DEFAULT_LOGIN_IP_MAX_ATTEMPTS",
    "DEFAULT_LOGIN_WINDOW_SECONDS",
    "DEFAULT_STAFF_MESSAGE_MAX_REQUESTS",
    "DEFAULT_STAFF_MESSAGE_WINDOW_SECONDS",
    "DEFAULT_STAFF_UPLOAD_MAX_REQUESTS",
    "DEFAULT_STAFF_UPLOAD_WINDOW_SECONDS",
    "ClockFn",
    "PlatformRateLimitBucket",
    "RateLimitDecision",
    "RateLimitPolicies",
    "RateLimitRule",
    "RateLimiter",
    "default_utc_clock",
]
