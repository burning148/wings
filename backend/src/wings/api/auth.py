"""基于签名 HttpOnly Cookie 的会话工具、auth_version 实时失效与强制改密门禁（零 SQL）。"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from fastapi import HTTPException, Request, status

from wings.api.config import AppSettings
from wings.platform.workspace import StaffAuthService, StaffPrincipal
from wings.shared import AuthorizationError

SESSION_COOKIE_NAME = "wings_session"
_TOKEN_PREFIX = "wings_sess"

# 强制首次改密门禁下唯一放行的已认证接口路径白名单
PASSWORD_CHANGE_ALLOWED_PATHS: frozenset[str] = frozenset(
    {
        "/api/v1/auth/me",
        "/api/v1/auth/change-password",
        "/api/v1/auth/logout",
    }
)

AuthenticatedStaff = StaffPrincipal


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(encoded: str) -> bytes | None:
    padding = "=" * (-len(encoded) % 4)
    try:
        return base64.urlsafe_b64decode((encoded + padding).encode("ascii"))
    except ValueError:
        return None


def _sign_payload(payload_b64: str, secret: str) -> str:
    digest = hmac.new(
        secret.encode("utf-8"),
        payload_b64.encode("utf-8"),
        hashlib.sha256,
    ).digest()
    return _b64url_encode(digest)


def create_session_token(
    staff: StaffPrincipal,
    *,
    secret: str,
    ttl_hours: int,
    now: datetime | None = None,
) -> str:
    """为员工账号（StaffAccount）签发携带过期时间与 auth_version（av）的会话令牌。"""
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(hours=ttl_hours)
    payload = {
        "sub": staff.id,
        "role": staff.display_role_code,
        "av": int(staff.auth_version),
        "exp": int(expires_at.timestamp()),
    }
    payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    payload_b64 = _b64url_encode(payload_bytes)
    sig_b64 = _sign_payload(payload_b64, secret)
    return f"{_TOKEN_PREFIX}.{payload_b64}.{sig_b64}"


def parse_session_token(
    token: str,
    *,
    secret: str,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """校验会话令牌的 HMAC 签名、有效期与 av 声明，返回声明载荷或 None。"""
    if not token or not token.isascii():
        return None
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != _TOKEN_PREFIX:
        return None
    _, payload_b64, sig_b64 = parts
    expected_sig = _sign_payload(payload_b64, secret)
    if not hmac.compare_digest(sig_b64.encode("utf-8"), expected_sig.encode("utf-8")):
        return None
    raw_bytes = _b64url_decode(payload_b64)
    if raw_bytes is None:
        return None
    try:
        raw_payload: Any = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    if not isinstance(raw_payload, dict):
        return None
    payload = cast(dict[str, Any], raw_payload)
    sub = payload.get("sub")
    exp = payload.get("exp")
    av = payload.get("av")
    if (
        not isinstance(sub, str)
        or not sub
        or not isinstance(exp, int)
        or isinstance(exp, bool)
        or not isinstance(av, int)
        or isinstance(av, bool)
        or av < 1
    ):
        return None
    current_ts = int((now or datetime.now(UTC)).timestamp())
    if exp <= current_ts:
        return None
    return payload


def extract_session_token(request: Request) -> str | None:
    """从显式 Authorization Bearer 请求头或签名 Cookie 中提取会话令牌。"""
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            candidate = parts[1].strip()
            if candidate.startswith(f"{_TOKEN_PREFIX}."):
                return candidate
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_val and cookie_val.startswith(f"{_TOKEN_PREFIX}."):
        return cookie_val.strip()
    return None


def _is_password_change_exempt(path: str) -> bool:
    normalized = path.rstrip("/") or "/"
    return normalized in PASSWORD_CHANGE_ALLOWED_PATHS


def build_staff_auth_dependencies(
    *,
    settings: AppSettings,
    get_auth_service: Callable[[], StaffAuthService],
) -> tuple[
    Callable[[Request], Awaitable[StaffPrincipal | None]],
    Callable[[Request], Awaitable[StaffPrincipal]],
]:
    """返回 `(get_optional_staff, require_staff)` FastAPI 依赖函数。"""

    async def get_optional_staff(request: Request) -> StaffPrincipal | None:
        raw_token = extract_session_token(request)
        if raw_token is None:
            return None
        claims = parse_session_token(raw_token, secret=settings.effective_session_secret)
        if claims is None:
            return None
        return await get_auth_service().get_active_staff(
            str(claims["sub"]),
            expected_auth_version=int(claims["av"]),
        )

    async def require_staff(request: Request) -> StaffPrincipal:
        staff = await get_optional_staff(request)
        if staff is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )
        if staff.must_change_password and not _is_password_change_exempt(request.url.path):
            raise AuthorizationError(
                "请先修改初始密码后再继续访问系统",
                code="password_change_required",
            )
        return staff

    return get_optional_staff, require_staff
