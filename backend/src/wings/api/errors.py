"""将 WingsError 领域异常体系集中映射为 HTTP 异常响应（ADR-0008）。"""

from __future__ import annotations

from typing import Any, cast

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from wings.shared import (
    AuthenticationError,
    AuthorizationError,
    DomainValidationError,
    EntityNotFoundError,
    IdempotencyConflictError,
    InvalidOperationError,
    ServiceUnavailableError,
    TooManyRequestsError,
)


def register_domain_error_handlers(app: FastAPI) -> None:
    """为平台与领域异常注册全局 FastAPI 异常处理器。"""

    @app.exception_handler(EntityNotFoundError)
    async def handle_not_found(request: Request, exc: EntityNotFoundError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_404_NOT_FOUND,
            content={"detail": exc.message},
        )

    @app.exception_handler(AuthenticationError)
    async def handle_unauthorized(request: Request, exc: AuthenticationError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_401_UNAUTHORIZED,
            content={"detail": exc.message},
        )

    @app.exception_handler(AuthorizationError)
    async def handle_forbidden(request: Request, exc: AuthorizationError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_403_FORBIDDEN,
            content={"detail": exc.message, "code": exc.code},
        )

    @app.exception_handler(InvalidOperationError)
    async def handle_bad_request(request: Request, exc: InvalidOperationError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_400_BAD_REQUEST,
            content={"detail": exc.message},
        )

    @app.exception_handler(IdempotencyConflictError)
    async def handle_conflict(request: Request, exc: IdempotencyConflictError) -> JSONResponse:
        del request
        structured = exc.details.get("structured_detail")
        detail: dict[str, Any] | str = (
            cast(dict[str, Any], structured) if isinstance(structured, dict) else exc.message
        )
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={"detail": detail},
        )

    @app.exception_handler(DomainValidationError)
    async def handle_validation(request: Request, exc: DomainValidationError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": exc.message},
        )

    @app.exception_handler(ServiceUnavailableError)
    async def handle_unavailable(request: Request, exc: ServiceUnavailableError) -> JSONResponse:
        del request
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"detail": exc.message},
        )

    @app.exception_handler(TooManyRequestsError)
    async def handle_too_many_requests(request: Request, exc: TooManyRequestsError) -> JSONResponse:
        del request
        headers: dict[str, str] | None = None
        if exc.retry_after_seconds is not None:
            headers = {"Retry-After": str(max(1, int(exc.retry_after_seconds)))}
        return JSONResponse(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            content={"detail": exc.message},
            headers=headers,
        )
