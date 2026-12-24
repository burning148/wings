"""Wings 基础领域异常层级（零数据库 / 零 LLM 导入）。"""

from __future__ import annotations

from typing import Any


class WingsError(Exception):
    """携带机器可读错误码与可选明细的基础领域异常。"""

    default_code: str = "wings_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.details: dict[str, Any] = dict(details) if details is not None else {}


class DomainValidationError(WingsError):
    """当违反领域不变量或值对象约束时抛出。"""

    default_code = "domain_validation_error"


class AuthorizationError(WingsError):
    """当操作员角色缺少执行目标动作的权限时抛出。"""

    default_code = "authorization_error"


class IdempotencyConflictError(WingsError):
    """当幂等写入与已持久化的历史操作发生冲突时抛出。"""

    default_code = "idempotency_conflict"


class ConfigurationError(WingsError):
    """当启动或运行时配置校验违反快速失败（Fail-Fast）约束时抛出。"""

    default_code = "configuration_error"


class EntityNotFoundError(WingsError):
    """当请求的领域记录或处置事项（WorkItem）不存在时抛出。"""

    default_code = "entity_not_found"


class AuthenticationError(WingsError):
    """当身份认证凭据或会话状态无效时抛出。"""

    default_code = "unauthorized"


class InvalidOperationError(WingsError):
    """当请求的操作对目标资源或载荷无效时抛出。"""

    default_code = "bad_request"


class ServiceUnavailableError(WingsError):
    """当所需的运行时服务依赖不可用时抛出。"""

    default_code = "service_unavailable"


class TooManyRequestsError(WingsError):
    """当触发单账号并发上限或频率保护时抛出。"""

    default_code = "too_many_requests"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message, code=code, details=details)
        self.retry_after_seconds: int | None = (
            max(1, int(retry_after_seconds)) if retry_after_seconds is not None else None
        )
