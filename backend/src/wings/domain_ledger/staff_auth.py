"""StaffAccount password hashing, verification, and idempotent local account seeding."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from wings.domain_ledger.models import StaffAccount

_PBKDF2_ALGO = "sha256"
_PBKDF2_ITERATIONS = 200_000
_PBKDF2_PREFIX = "pbkdf2_sha256"


@dataclass(frozen=True)
class StaffSeedAccount:
    """Seed definition for a local staff account."""

    id: str
    email: str
    phone: str
    display_name: str
    role: str
    password: str


DEFAULT_STAFF_SEED: tuple[StaffSeedAccount, ...] = (
    StaffSeedAccount(
        id="STAFF-CS-001",
        email="lin.xiao@wings-hr.cn",
        phone="13900002001",
        display_name="林晓",
        role="CaseSpecialist",
        password="wings-staff-123",
    ),
    StaffSeedAccount(
        id="STAFF-CR-001",
        email="chen.mo@wings-hr.cn",
        phone="13900002002",
        display_name="陈默",
        role="ComplianceReviewer",
        password="wings-risk-123",
    ),
)


def hash_password(password: str) -> str:
    """Hash a plaintext password using PBKDF2-HMAC-SHA256 with a random 16-byte salt."""
    if not password:
        raise ValueError("Password must not be empty")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        _PBKDF2_ALGO,
        password.encode("utf-8"),
        salt,
        _PBKDF2_ITERATIONS,
    )
    return f"{_PBKDF2_PREFIX}${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    if not password or not stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 4:
        return False
    prefix, iter_raw, salt_hex, digest_hex = parts
    if prefix != _PBKDF2_PREFIX:
        return False
    try:
        iterations = int(iter_raw)
        salt = bytes.fromhex(salt_hex)
        expected_digest = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    if iterations <= 0:
        return False
    candidate = hashlib.pbkdf2_hmac(
        _PBKDF2_ALGO,
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(candidate, expected_digest)


def _build_staff_account_row(item: StaffSeedAccount, now: datetime) -> StaffAccount:
    """Create a StaffAccount ORM entity from a seed definition."""
    return StaffAccount(
        id=item.id,
        email=item.email.lower(),
        phone=item.phone,
        display_name=item.display_name,
        role=item.role,
        password_hash=hash_password(item.password),
        is_active=True,
        created_at=now,
        updated_at=now,
    )


async def ensure_default_staff_accounts(session: AsyncSession) -> int:
    """Idempotently ensure default CaseSpecialist and ComplianceReviewer accounts exist."""
    now = datetime.now(UTC)
    existing_emails = set((await session.scalars(select(StaffAccount.email))).all())
    inserted = 0
    for item in DEFAULT_STAFF_SEED:
        if item.email.lower() in existing_emails:
            continue
        session.add(_build_staff_account_row(item, now))
        inserted += 1
    if inserted > 0:
        await session.flush()
    return inserted


def ensure_default_staff_accounts_sync(sqlalchemy_url: str) -> int:
    """Synchronous bootstrap helper to seed default StaffAccount rows after migration."""
    engine = create_engine(sqlalchemy_url)
    try:
        with Session(engine) as session:
            now = datetime.now(UTC)
            existing_emails = set(session.scalars(select(StaffAccount.email)).all())
            inserted = 0
            for item in DEFAULT_STAFF_SEED:
                if item.email.lower() in existing_emails:
                    continue
                session.add(_build_staff_account_row(item, now))
                inserted += 1
            if inserted > 0:
                session.commit()
            return inserted
    finally:
        engine.dispose()
