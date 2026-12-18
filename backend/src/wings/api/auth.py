"""Signed HttpOnly cookie session utilities and StaffAccount auth dependencies (zero SQL)."""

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

SESSION_COOKIE_NAME = "wings_session"
_TOKEN_PREFIX = "wings_sess"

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
        payload_b64.encode("ascii"),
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
    """Sign an expiration-bounded session token for a StaffAccount."""
    issued_at = now or datetime.now(UTC)
    expires_at = issued_at + timedelta(hours=ttl_hours)
    payload = {
        "sub": staff.id,
        "role": staff.role.value,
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
    """Verify HMAC signature and expiry on a session token, returning claims or None."""
    if not token:
        return None
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != _TOKEN_PREFIX:
        return None
    _, payload_b64, sig_b64 = parts
    expected_sig = _sign_payload(payload_b64, secret)
    if not hmac.compare_digest(sig_b64, expected_sig):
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
    if not isinstance(sub, str) or not sub or not isinstance(exp, int):
        return None
    current_ts = int((now or datetime.now(UTC)).timestamp())
    if exp <= current_ts:
        return None
    return payload


def extract_session_token(request: Request) -> str | None:
    """Extract a signed session token from cookie or Authorization Bearer header."""
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_val and cookie_val.startswith(f"{_TOKEN_PREFIX}."):
        return cookie_val.strip()
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            candidate = parts[1].strip()
            if candidate.startswith(f"{_TOKEN_PREFIX}."):
                return candidate
    return None


def build_staff_auth_dependencies(
    *,
    settings: AppSettings,
    get_auth_service: Callable[[], StaffAuthService],
) -> tuple[
    Callable[[Request], Awaitable[StaffPrincipal | None]],
    Callable[[Request], Awaitable[StaffPrincipal]],
]:
    """Return `(get_optional_staff, require_staff)` FastAPI dependencies."""

    async def get_optional_staff(request: Request) -> StaffPrincipal | None:
        raw_token = extract_session_token(request)
        if raw_token is None:
            return None
        claims = parse_session_token(raw_token, secret=settings.effective_session_secret)
        if claims is None:
            return None
        return await get_auth_service().get_active_staff(str(claims["sub"]))

    async def require_staff(request: Request) -> StaffPrincipal:
        staff = await get_optional_staff(request)
        if staff is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Authentication required",
            )
        return staff

    return get_optional_staff, require_staff
