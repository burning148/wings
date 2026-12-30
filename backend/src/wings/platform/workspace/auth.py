"""员工账号（StaffAccount）鉴权服务、RBAC 幂等初始化、密码管理与实时会话校验。"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import create_engine, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from wings.delivery_and_audit import SecurityAuditService
from wings.platform.workspace.models import (
    PermissionRecord,
    RolePermissionRecord,
    RoleRecord,
    StaffAccount,
    StaffDataScopeRecord,
    StaffRoleRecord,
)
from wings.platform.workspace.principal import StaffPrincipal
from wings.shared import (
    BUILTIN_ROLE_DEFINITIONS,
    BUILTIN_ROLE_SYSTEM_ADMIN,
    STANDARD_PERMISSION_DEFINITIONS,
    ActorRole,
    AuthenticationError,
    DataScope,
    DomainValidationError,
    InvalidOperationError,
)

_PBKDF2_ALGO = "sha256"
_PBKDF2_ITERATIONS = 200_000
_PBKDF2_PREFIX = "pbkdf2_sha256"
MIN_PASSWORD_LENGTH = 8


@dataclass(frozen=True)
class StaffSeedAccount:
    """本地员工账号的种子定义。"""

    id: str
    email: str
    phone: str
    display_name: str
    role: str
    password: str
    must_change_password: bool = False


DEFAULT_STAFF_SEED: tuple[StaffSeedAccount, ...] = (
    StaffSeedAccount(
        id="STAFF-CS-001",
        email="lin.xiao@wings-hr.cn",
        phone="13900002001",
        display_name="林晓",
        role=ActorRole.OPERATOR.value,
        password="wings-staff-123",
    ),
    StaffSeedAccount(
        id="STAFF-CR-001",
        email="chen.mo@wings-hr.cn",
        phone="13900002002",
        display_name="陈默",
        role=ActorRole.OPERATOR.value,
        password="wings-risk-123",
    ),
    StaffSeedAccount(
        id="STAFF-ADMIN-001",
        email="admin@wings-hr.cn",
        phone="13900002000",
        display_name="系统管理员",
        role=BUILTIN_ROLE_SYSTEM_ADMIN,
        password="wings-admin-123",
    ),
)


def hash_password(password: str) -> str:
    """使用随机 16 字节盐与 PBKDF2-HMAC-SHA256 对明文密码进行哈希。"""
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
    """校验明文密码与已存储的 PBKDF2-HMAC-SHA256 哈希是否匹配。"""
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
    """根据种子定义构建 StaffAccount ORM 实体。"""
    return StaffAccount(
        id=item.id,
        email=item.email.lower(),
        phone=item.phone,
        display_name=item.display_name,
        role=item.role,
        password_hash=hash_password(item.password),
        is_active=True,
        auth_version=1,
        must_change_password=item.must_change_password,
        created_at=now,
        updated_at=now,
    )


async def ensure_rbac_foundation(session: AsyncSession) -> None:
    """幂等初始化标准权限码字典、2 个内置角色及其默认权限包（不覆盖自定义改动）。"""
    now = datetime.now(UTC)
    for perm in STANDARD_PERMISSION_DEFINITIONS:
        await session.execute(
            pg_insert(PermissionRecord)
            .values(
                code=perm.code,
                category=perm.category,
                name=perm.name,
                description=perm.description,
                is_builtin=perm.is_builtin,
                created_at=now,
            )
            .on_conflict_do_nothing(index_elements=["code"])
        )

    role_ids_by_code: dict[str, str] = {}
    for role in BUILTIN_ROLE_DEFINITIONS:
        await session.execute(
            pg_insert(RoleRecord)
            .values(
                id=role.id,
                code=role.code,
                name=role.name,
                description=role.description,
                is_builtin=role.is_builtin,
                created_at=now,
                updated_at=now,
            )
            .on_conflict_do_nothing(index_elements=["code"])
        )
        role_row = await session.scalar(select(RoleRecord).where(RoleRecord.code == role.code))
        if role_row is not None:
            role_ids_by_code[role.code] = role_row.id
            for perm_code in role.permission_codes:
                await session.execute(
                    pg_insert(RolePermissionRecord)
                    .values(
                        role_id=role_row.id,
                        permission_code=perm_code,
                        created_at=now,
                    )
                    .on_conflict_do_nothing(index_elements=["role_id", "permission_code"])
                )
    await session.flush()


def _ensure_rbac_foundation_sync(session: Session) -> dict[str, str]:
    """同步会话内幂等初始化标准权限码字典与 2 个内置角色，返回 `role_code -> role_id`。"""
    now = datetime.now(UTC)
    existing_perms = set(session.scalars(select(PermissionRecord.code)).all())
    for perm in STANDARD_PERMISSION_DEFINITIONS:
        if perm.code in existing_perms:
            continue
        session.add(
            PermissionRecord(
                code=perm.code,
                category=perm.category,
                name=perm.name,
                description=perm.description,
                is_builtin=perm.is_builtin,
                created_at=now,
            )
        )
    session.flush()

    existing_roles = {r.code: r for r in session.scalars(select(RoleRecord)).all()}
    for role in BUILTIN_ROLE_DEFINITIONS:
        if role.code not in existing_roles:
            row = RoleRecord(
                id=role.id,
                code=role.code,
                name=role.name,
                description=role.description,
                is_builtin=role.is_builtin,
                created_at=now,
                updated_at=now,
            )
            session.add(row)
            existing_roles[role.code] = row
    session.flush()

    existing_rp = set(
        session.execute(
            select(RolePermissionRecord.role_id, RolePermissionRecord.permission_code)
        ).all()
    )
    for role in BUILTIN_ROLE_DEFINITIONS:
        role_id = existing_roles[role.code].id
        for perm_code in role.permission_codes:
            if (role_id, perm_code) in existing_rp:
                continue
            session.add(
                RolePermissionRecord(
                    role_id=role_id,
                    permission_code=perm_code,
                    created_at=now,
                )
            )
    session.flush()
    return {code: r.id for code, r in existing_roles.items()}


async def _backfill_staff_roles(session: AsyncSession, now: datetime) -> None:
    """仅为尚无角色绑定的存量账号补齐角色，不改变管理员已设置的数据域。"""
    role_rows = (await session.scalars(select(RoleRecord))).all()
    role_id_by_code = {r.code: r.id for r in role_rows}
    accounts = (await session.scalars(select(StaffAccount))).all()
    staff_with_roles = set((await session.scalars(select(StaffRoleRecord.staff_id))).all())

    for acc in accounts:
        if acc.id not in staff_with_roles:
            role_id = role_id_by_code.get(acc.role)
            if role_id is not None:
                await session.execute(
                    pg_insert(StaffRoleRecord)
                    .values(staff_id=acc.id, role_id=role_id, created_at=now)
                    .on_conflict_do_nothing(index_elements=["staff_id", "role_id"])
                )
    await session.flush()


async def ensure_default_staff_accounts(session: AsyncSession) -> int:
    """幂等确保权限字典、内置角色及默认演示账号存在，不恢复已清空的授权。"""
    now = datetime.now(UTC)
    await ensure_rbac_foundation(session)
    existing_emails = set((await session.scalars(select(StaffAccount.email))).all())
    inserted = 0
    inserted_staff_ids: list[str] = []
    for item in DEFAULT_STAFF_SEED:
        if item.email.lower() in existing_emails:
            continue
        account = _build_staff_account_row(item, now)
        session.add(account)
        inserted_staff_ids.append(account.id)
        inserted += 1
    if inserted > 0:
        await session.flush()
    await _backfill_staff_roles(session, now)
    for staff_id in inserted_staff_ids:
        await session.execute(
            pg_insert(StaffDataScopeRecord)
            .values(
                id=f"SDS-INIT-{hashlib.md5(staff_id.encode('utf-8')).hexdigest()}",
                staff_id=staff_id,
                scope_type="all",
                client_id=None,
                site_id=None,
                created_at=now,
            )
            .on_conflict_do_nothing()
        )
    await session.flush()
    return inserted


def ensure_default_staff_accounts_sync(sqlalchemy_url: str) -> int:
    """同步初始化 RBAC 与新 seed 账号，不覆盖存量账号的数据域设置。"""
    engine = create_engine(sqlalchemy_url)
    try:
        with Session(engine) as session:
            now = datetime.now(UTC)
            role_id_by_code = _ensure_rbac_foundation_sync(session)
            existing_emails = set(session.scalars(select(StaffAccount.email)).all())
            inserted = 0
            inserted_staff_ids: list[str] = []
            for item in DEFAULT_STAFF_SEED:
                if item.email.lower() in existing_emails:
                    continue
                account = _build_staff_account_row(item, now)
                session.add(account)
                inserted_staff_ids.append(account.id)
                inserted += 1
            session.flush()

            accounts = list(session.scalars(select(StaffAccount)).all())
            staff_with_roles = set(session.scalars(select(StaffRoleRecord.staff_id)).all())
            for acc in accounts:
                if acc.id not in staff_with_roles:
                    role_id = role_id_by_code.get(acc.role)
                    if role_id is not None:
                        session.add(
                            StaffRoleRecord(
                                staff_id=acc.id,
                                role_id=role_id,
                                created_at=now,
                            )
                        )
            for staff_id in inserted_staff_ids:
                session.add(
                    StaffDataScopeRecord(
                        id=f"SDS-INIT-{hashlib.md5(staff_id.encode('utf-8')).hexdigest()}",
                        staff_id=staff_id,
                        scope_type="all",
                        client_id=None,
                        site_id=None,
                        created_at=now,
                    )
                )
            session.commit()
            return inserted
    finally:
        engine.dispose()


async def load_staff_principal(session: AsyncSession, row: StaffAccount) -> StaffPrincipal:
    """从数据库实时联查员工多角色、去重生效权限码与 DataScope 组装 StaffPrincipal。"""
    role_rows = (
        await session.execute(
            select(RoleRecord.id, RoleRecord.code)
            .join(StaffRoleRecord, StaffRoleRecord.role_id == RoleRecord.id)
            .where(StaffRoleRecord.staff_id == row.id)
            .order_by(RoleRecord.code.asc())
        )
    ).all()
    role_ids = [r[0] for r in role_rows]
    role_codes = tuple(r[1] for r in role_rows)

    permissions: frozenset[str] = frozenset()
    if role_ids:
        perm_codes = (
            await session.scalars(
                select(RolePermissionRecord.permission_code).where(
                    RolePermissionRecord.role_id.in_(role_ids)
                )
            )
        ).all()
        permissions = frozenset(perm_codes)

    scope_rows = (
        await session.execute(
            select(
                StaffDataScopeRecord.scope_type,
                StaffDataScopeRecord.client_id,
                StaffDataScopeRecord.site_id,
            ).where(StaffDataScopeRecord.staff_id == row.id)
        )
    ).all()
    data_scope = (
        DataScope.from_grants([(st, cid, sid) for st, cid, sid in scope_rows])
        if scope_rows
        else DataScope.empty()
    )

    return StaffPrincipal(
        id=row.id,
        email=row.email,
        phone=row.phone,
        display_name=row.display_name,
        roles=role_codes,
        permissions=permissions,
        data_scope=data_scope,
        auth_version=int(row.auth_version),
        must_change_password=bool(row.must_change_password),
        primary_role=row.role,
    )


class StaffAuthService:
    """纯平台侧员工账号（StaffAccount）凭证校验、实时权限加载与改密服务。"""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        security_audit: SecurityAuditService | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._security_audit = security_audit or SecurityAuditService()

    async def authenticate(self, *, account: str, password: str) -> StaffPrincipal:
        """校验邮箱/手机号与密码并返回携带最新权限与数据域的活跃 StaffPrincipal。"""
        normalized = account.strip()
        lowered = normalized.lower()
        async with self._session_factory() as session:
            row = await session.scalar(
                select(StaffAccount).where(
                    or_(
                        func.lower(StaffAccount.email) == lowered,
                        StaffAccount.phone == normalized,
                    )
                )
            )
            if row is None or not row.is_active or not verify_password(password, row.password_hash):
                raise AuthenticationError("账号或密码错误")
            return await load_staff_principal(session, row)

    async def get_active_staff(
        self,
        staff_id: str,
        *,
        expected_auth_version: int | None = None,
    ) -> StaffPrincipal | None:
        """按 staff_id 与可选 auth_version 实时校验活跃态并组装最新 StaffPrincipal。"""
        async with self._session_factory() as session:
            row = await session.scalar(
                select(StaffAccount).where(
                    StaffAccount.id == staff_id,
                    StaffAccount.is_active.is_(True),
                )
            )
            if row is None:
                return None
            if (
                expected_auth_version is not None
                and int(row.auth_version) != expected_auth_version
            ):
                return None
            return await load_staff_principal(session, row)

    async def revoke_sessions(self, *, staff_id: str) -> None:
        """递增 auth_version 使该员工已签发的全部会话令牌立即失效。"""
        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            row = await session.scalar(
                select(StaffAccount)
                .where(StaffAccount.id == staff_id)
                .with_for_update()
            )
            if row is None:
                return
            row.auth_version = int(row.auth_version) + 1
            row.updated_at = now
            await session.flush()

    async def change_password(
        self,
        *,
        staff_id: str,
        current_password: str,
        new_password: str,
    ) -> StaffPrincipal:
        """员工自主改密：校验旧密码、清零强制改密标记、递增 auth_version 并写入审计。"""
        if len(new_password) < MIN_PASSWORD_LENGTH:
            raise DomainValidationError(f"新密码长度至少为 {MIN_PASSWORD_LENGTH} 位")
        if new_password == current_password:
            raise DomainValidationError("新密码不能与当前密码相同")

        now = datetime.now(UTC)
        async with self._session_factory() as session, session.begin():
            row = await session.scalar(
                select(StaffAccount)
                .where(StaffAccount.id == staff_id)
                .with_for_update()
            )
            if row is None or not row.is_active:
                raise AuthenticationError("账号不存在或已停用")
            if not verify_password(current_password, row.password_hash):
                raise InvalidOperationError("当前密码不正确")

            old_version = int(row.auth_version)
            old_must_change = bool(row.must_change_password)
            row.password_hash = hash_password(new_password)
            row.must_change_password = False
            row.auth_version = old_version + 1
            row.updated_at = now
            await session.flush()

            await self._security_audit.record_permission_change(
                session,
                actor_staff_id=row.id,
                actor_role=row.role,
                action="password_changed_by_self",
                target_type="StaffAccount",
                target_id=row.id,
                before={
                    "auth_version": old_version,
                    "must_change_password": old_must_change,
                },
                after={
                    "auth_version": int(row.auth_version),
                    "must_change_password": False,
                },
                reason="员工自主修改密码",
                created_at=now,
            )
            return await load_staff_principal(session, row)
