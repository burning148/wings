"""基于单一 PostgreSQL 的可配置轻量频次限流器（ADR-0017）。

采用单条原子 `INSERT ... ON CONFLICT DO UPDATE RETURNING hit_count` 递增固定时间窗口计数，
不引入 Redis 或任何外部有状态中间件，天然支持多 Worker 进程无竞态共享与可注入时钟测试。
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.platform.rate_limit.models import PlatformRateLimitBucket
from wings.shared import TooManyRequestsError

ClockFn = Callable[[], datetime]

DEFAULT_LOGIN_IP_MAX_ATTEMPTS = 30
DEFAULT_LOGIN_ACCOUNT_MAX_ATTEMPTS = 10
DEFAULT_LOGIN_WINDOW_SECONDS = 60

DEFAULT_EVENT_INGEST_MAX_REQUESTS = 120
DEFAULT_EVENT_INGEST_WINDOW_SECONDS = 60

DEFAULT_STAFF_MESSAGE_MAX_REQUESTS = 60
DEFAULT_STAFF_MESSAGE_WINDOW_SECONDS = 60

DEFAULT_STAFF_UPLOAD_MAX_REQUESTS = 30
DEFAULT_STAFF_UPLOAD_WINDOW_SECONDS = 60

_MAX_BUCKET_KEY_LEN = 256


def default_utc_clock() -> datetime:
    """默认 UTC 系统时钟。"""
    return datetime.now(tz=UTC)


@dataclass(frozen=True)
class RateLimitRule:
    """单维度固定时间窗口限流规则；`limit <= 0` 或 `window_seconds <= 0` 表示关闭该规则。"""

    limit: int
    window_seconds: int = 60

    @property
    def enabled(self) -> bool:
        """当前规则是否启用。"""
        return self.limit > 0 and self.window_seconds > 0


@dataclass(frozen=True)
class RateLimitPolicies:
    """三道平台限流及预留附件上传槽位的聚合策略配置。"""

    login_ip: RateLimitRule = field(
        default_factory=lambda: RateLimitRule(
            limit=DEFAULT_LOGIN_IP_MAX_ATTEMPTS,
            window_seconds=DEFAULT_LOGIN_WINDOW_SECONDS,
        )
    )
    login_account: RateLimitRule = field(
        default_factory=lambda: RateLimitRule(
            limit=DEFAULT_LOGIN_ACCOUNT_MAX_ATTEMPTS,
            window_seconds=DEFAULT_LOGIN_WINDOW_SECONDS,
        )
    )
    event_ingest: RateLimitRule = field(
        default_factory=lambda: RateLimitRule(
            limit=DEFAULT_EVENT_INGEST_MAX_REQUESTS,
            window_seconds=DEFAULT_EVENT_INGEST_WINDOW_SECONDS,
        )
    )
    staff_message: RateLimitRule = field(
        default_factory=lambda: RateLimitRule(
            limit=DEFAULT_STAFF_MESSAGE_MAX_REQUESTS,
            window_seconds=DEFAULT_STAFF_MESSAGE_WINDOW_SECONDS,
        )
    )
    # Phase 3 预留：附件上传频次限流策略槽位
    staff_upload: RateLimitRule = field(
        default_factory=lambda: RateLimitRule(
            limit=DEFAULT_STAFF_UPLOAD_MAX_REQUESTS,
            window_seconds=DEFAULT_STAFF_UPLOAD_WINDOW_SECONDS,
        )
    )


@dataclass(frozen=True)
class RateLimitDecision:
    """单次限流检查结果。"""

    allowed: bool
    limit: int
    count: int
    retry_after_seconds: int
    window_start: datetime
    expires_at: datetime


def _normalize_account(raw_account: str) -> str:
    """归一化登录账号（去除首尾空白并转小写，与 StaffAuthService 保持一致）。"""
    return raw_account.strip().lower()


def _normalize_ip(raw_ip: str) -> str:
    """归一化客户端 IP 字符串。"""
    cleaned = raw_ip.strip().lower()
    return cleaned or "unknown"


def _build_bucket_key(scope: str, identifier: str) -> str:
    """构造长度受控的限流桶键，超长输入自动做 SHA-256 摘要截断。"""
    prefix = f"{scope}:"
    candidate = f"{prefix}{identifier}"
    if len(candidate) <= _MAX_BUCKET_KEY_LEN:
        return candidate
    digest = hashlib.sha256(identifier.encode("utf-8")).hexdigest()
    return f"{prefix}sha256:{digest}"


def _compute_window(now_utc: datetime, window_seconds: int) -> tuple[datetime, datetime, int]:
    """根据当前 UTC 时间与窗口秒数计算对齐的窗口起止及剩余冷却秒数。"""
    epoch_seconds = now_utc.timestamp()
    window_index = int(epoch_seconds // window_seconds)
    window_start_epoch = window_index * window_seconds
    window_end_epoch = (window_index + 1) * window_seconds
    window_start = datetime.fromtimestamp(window_start_epoch, tz=UTC)
    expires_at = datetime.fromtimestamp(window_end_epoch, tz=UTC)
    retry_after_seconds = max(1, math.ceil(window_end_epoch - epoch_seconds))
    return window_start, expires_at, retry_after_seconds


class RateLimiter:
    """基于 PostgreSQL 持久化固定窗口计数的多 Worker 安全限流器。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        policies: RateLimitPolicies | None = None,
        clock: ClockFn = default_utc_clock,
    ) -> None:
        self._session_factory = session_factory
        self._policies = policies or RateLimitPolicies()
        self._clock = clock

    @property
    def policies(self) -> RateLimitPolicies:
        """返回当前生效的限流策略集合。"""
        return self._policies

    async def hit(self, bucket_key: str, rule: RateLimitRule) -> RateLimitDecision:
        """对指定桶键执行原子递增并返回放行判定。"""
        now_utc = self._clock().astimezone(UTC)
        if not rule.enabled:
            return RateLimitDecision(
                allowed=True,
                limit=rule.limit,
                count=0,
                retry_after_seconds=0,
                window_start=now_utc,
                expires_at=now_utc,
            )

        window_start, expires_at, retry_after_seconds = _compute_window(
            now_utc,
            rule.window_seconds,
        )
        safe_key = (
            bucket_key
            if len(bucket_key) <= _MAX_BUCKET_KEY_LEN
            else _build_bucket_key("key", bucket_key)
        )

        stmt = pg_insert(PlatformRateLimitBucket).values(
            bucket_key=safe_key,
            window_start=window_start,
            hit_count=1,
            expires_at=expires_at,
            updated_at=now_utc,
        )
        upsert_stmt = stmt.on_conflict_do_update(
            index_elements=[
                PlatformRateLimitBucket.bucket_key,
                PlatformRateLimitBucket.window_start,
            ],
            set_={
                "hit_count": PlatformRateLimitBucket.hit_count + 1,
                "updated_at": stmt.excluded.updated_at,
            },
        ).returning(PlatformRateLimitBucket.hit_count)

        # 使用独立短事务立即提交，避免上层业务异常回滚丢失限流计数或污染业务幂等台账。
        async with self._session_factory() as session:
            result = await session.execute(upsert_stmt)
            hit_count = int(result.scalar_one())
            await session.commit()

        allowed = hit_count <= rule.limit
        return RateLimitDecision(
            allowed=allowed,
            limit=rule.limit,
            count=hit_count,
            retry_after_seconds=retry_after_seconds if not allowed else 0,
            window_start=window_start,
            expires_at=expires_at,
        )

    async def check_or_raise(
        self,
        bucket_key: str,
        rule: RateLimitRule,
        *,
        detail: str = "请求过于频繁，请稍后再试",
        scope: str | None = None,
    ) -> RateLimitDecision:
        """原子递增计数；若超过规则上限则抛出携带 Retry-After 的 TooManyRequestsError。"""
        decision = await self.hit(bucket_key, rule)
        if not decision.allowed:
            details: dict[str, int | str] = {
                "limit": decision.limit,
                "window_seconds": rule.window_seconds,
                "retry_after_seconds": decision.retry_after_seconds,
            }
            if scope is not None:
                details["scope"] = scope
            raise TooManyRequestsError(
                detail,
                code="rate_limit_exceeded",
                details=details,
                retry_after_seconds=decision.retry_after_seconds,
            )
        return decision

    async def enforce_login(self, *, client_ip: str, account: str) -> None:
        """登录接口双维度防密码爆破限流（客户端 IP + 归一化账号）。"""
        ip_key = _build_bucket_key("login:ip", _normalize_ip(client_ip))
        await self.check_or_raise(
            ip_key,
            self._policies.login_ip,
            detail="登录尝试过于频繁，请稍后再试",
            scope="login_ip",
        )
        account_key = _build_bucket_key("login:account", _normalize_account(account))
        await self.check_or_raise(
            account_key,
            self._policies.login_account,
            detail="该账号登录尝试过于频繁，请稍后再试",
            scope="login_account",
        )

    async def enforce_event_ingest(self, *, source: str) -> None:
        """外部事件接入防风暴限流（如 ticket_messages、compliance_reviews）。"""
        normalized_source = source.strip().lower() or "default"
        event_key = _build_bucket_key("event_ingest", normalized_source)
        await self.check_or_raise(
            event_key,
            self._policies.event_ingest,
            detail="事件推送过于频繁，请稍后重试",
            scope=f"event_ingest:{normalized_source}",
        )

    async def enforce_staff_message(self, *, staff_id: str) -> None:
        """单员工每分钟发消息频次保护（覆盖同步与 SSE 流式发消息接口）。"""
        msg_key = _build_bucket_key("staff_message", staff_id.strip() or "unknown")
        await self.check_or_raise(
            msg_key,
            self._policies.staff_message,
            detail="发送消息过于频繁，请稍后再试",
            scope="staff_message",
        )

    async def enforce_staff_upload(self, *, staff_id: str) -> None:
        """单员工附件上传频次保护预留槽位（供 Phase 3 附件上传端点接入）。"""
        upload_key = _build_bucket_key("staff_upload", staff_id.strip() or "unknown")
        await self.check_or_raise(
            upload_key,
            self._policies.staff_upload,
            detail="上传操作过于频繁，请稍后再试",
            scope="staff_upload",
        )
