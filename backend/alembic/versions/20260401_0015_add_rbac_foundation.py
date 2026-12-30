"""建立三层解耦 RBAC 权限数据底座并扩展 staff_accounts / approval_requests（ADR-0017）。

Revision ID: 20260401_0015
Revises: 20260401_0014
Create Date: 2026-04-01 00:15:00
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

from wings.shared import (
    STANDARD_PERMISSION_DEFINITIONS,
    PermissionCode,
    RoleDefinition,
)

revision: str = "20260401_0015"
down_revision: str | Sequence[str] | None = "20260401_0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# 固定本版本的内置岗位定义，避免新版本应用代码改变历史迁移。
BUILTIN_ROLE_CASE_SPECIALIST = "CaseSpecialist"
BUILTIN_ROLE_COMPLIANCE_REVIEWER = "ComplianceReviewer"
BUILTIN_ROLE_SYSTEM_ADMIN = "SystemAdmin"

_LEGACY_ROLE_DEFINITIONS: tuple[RoleDefinition, ...] = (
    RoleDefinition(
        id="ROLE-CASE-SPECIALIST",
        code=BUILTIN_ROLE_CASE_SPECIALIST,
        name="处置专员",
        description="一线运营与客服人员，负责授权范围内的工作空间查证与常规工单审批。",
        permission_codes=(
            PermissionCode.WORKSPACE_USE.value,
            PermissionCode.LEDGER_READ.value,
            PermissionCode.APPROVAL_TICKET_STANDARD.value,
        ),
    ),
    RoleDefinition(
        id="ROLE-COMPLIANCE-REVIEWER",
        code=BUILTIN_ROLE_COMPLIANCE_REVIEWER,
        name="风控审核员",
        description="平台风控与法务人员，负责高危劳资投诉、合规拦截审批与重开更正。",
        permission_codes=(
            PermissionCode.WORKSPACE_USE.value,
            PermissionCode.LEDGER_READ.value,
            PermissionCode.APPROVAL_TICKET_STANDARD.value,
            PermissionCode.APPROVAL_RISK_HIGH.value,
            PermissionCode.WORK_ITEM_REOPEN_AMEND.value,
            PermissionCode.APPROVAL_LEDGER_WRITE.value,
            PermissionCode.COMPLIANCE_RULE_PUBLISH.value,
            PermissionCode.ATTACHMENT_VIEW_ORIGINAL.value,
        ),
    ),
    RoleDefinition(
        id="ROLE-SYSTEM-ADMIN",
        code=BUILTIN_ROLE_SYSTEM_ADMIN,
        name="系统管理员",
        description="系统治理人员，默认仅持有账号、角色、数据域与审计权限（与业务审批三权分立）。",
        permission_codes=(
            PermissionCode.ADMIN_STAFF_MANAGE.value,
            PermissionCode.ADMIN_ROLE_MANAGE.value,
            PermissionCode.ADMIN_DATA_SCOPE_MANAGE.value,
            PermissionCode.ADMIN_AUDIT_READ.value,
        ),
    ),
)


def upgrade() -> None:
    # 1. 功能权限点字典表（permissions）
    op.create_table(
        "permissions",
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("category", sa.String(length=32), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("code", name="pk_permissions"),
        schema="public",
    )
    op.create_index(
        "ix_permissions_category",
        "permissions",
        ["category"],
        unique=False,
        schema="public",
    )

    # 2. 权限角色表（roles）
    op.create_table(
        "roles",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_roles"),
        sa.UniqueConstraint("code", name="uq_roles_code"),
        schema="public",
    )
    op.create_index("ix_roles_code", "roles", ["code"], unique=True, schema="public")

    # 3. 角色-权限点关联表（role_permissions）
    op.create_table(
        "role_permissions",
        sa.Column("role_id", sa.String(length=64), nullable=False),
        sa.Column("permission_code", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["public.roles.id"],
            name="fk_role_permissions_role_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["permission_code"],
            ["public.permissions.code"],
            name="fk_role_permissions_permission_code",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("role_id", "permission_code", name="pk_role_permissions"),
        schema="public",
    )

    # 4. 员工账号-角色关联表（staff_roles）
    op.create_table(
        "staff_roles",
        sa.Column("staff_id", sa.String(length=64), nullable=False),
        sa.Column("role_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["staff_id"],
            ["public.staff_accounts.id"],
            name="fk_staff_roles_staff_id",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["public.roles.id"],
            name="fk_staff_roles_role_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("staff_id", "role_id", name="pk_staff_roles"),
        schema="public",
    )
    op.create_index(
        "ix_staff_roles_role_id",
        "staff_roles",
        ["role_id"],
        unique=False,
        schema="public",
    )

    # 5. 员工账号级数据域授权表（staff_data_scopes）
    op.create_table(
        "staff_data_scopes",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("staff_id", sa.String(length=64), nullable=False),
        sa.Column("scope_type", sa.String(length=16), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=True),
        sa.Column("site_id", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "scope_type IN ('all', 'client', 'site')",
            name="ck_staff_data_scopes_type",
        ),
        sa.CheckConstraint(
            "(scope_type = 'all' AND client_id IS NULL AND site_id IS NULL) OR "
            "(scope_type = 'client' AND client_id IS NOT NULL AND site_id IS NULL) OR "
            "(scope_type = 'site' AND site_id IS NOT NULL)",
            name="ck_staff_data_scopes_target",
        ),
        sa.ForeignKeyConstraint(
            ["staff_id"],
            ["public.staff_accounts.id"],
            name="fk_staff_data_scopes_staff_id",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_staff_data_scopes"),
        schema="public",
    )
    op.create_index(
        "ix_staff_data_scopes_staff_id",
        "staff_data_scopes",
        ["staff_id"],
        unique=False,
        schema="public",
    )
    op.create_index(
        "uq_staff_data_scopes_all",
        "staff_data_scopes",
        ["staff_id"],
        unique=True,
        schema="public",
        postgresql_where=sa.text("scope_type = 'all'"),
    )
    op.create_index(
        "uq_staff_data_scopes_client",
        "staff_data_scopes",
        ["staff_id", "client_id"],
        unique=True,
        schema="public",
        postgresql_where=sa.text("scope_type = 'client'"),
    )
    op.create_index(
        "uq_staff_data_scopes_site",
        "staff_data_scopes",
        ["staff_id", "site_id"],
        unique=True,
        schema="public",
        postgresql_where=sa.text("scope_type = 'site'"),
    )

    # 6. 扩展 staff_accounts：新增 auth_version 与 must_change_password，并放宽旧 role 约束
    op.add_column(
        "staff_accounts",
        sa.Column(
            "auth_version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        schema="public",
    )
    op.add_column(
        "staff_accounts",
        sa.Column(
            "must_change_password",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        schema="public",
    )
    op.create_check_constraint(
        "ck_staff_accounts_auth_version",
        "staff_accounts",
        "auth_version >= 1",
        schema="public",
    )
    op.drop_constraint(
        "ck_staff_accounts_role",
        "staff_accounts",
        type_="check",
        schema="public",
    )
    op.create_check_constraint(
        "ck_staff_accounts_role",
        "staff_accounts",
        "char_length(btrim(role)) > 0",
        schema="public",
    )

    # 7. 扩展 approval_requests：新增 required_permission 并按 assigned_role 平滑回填
    op.add_column(
        "approval_requests",
        sa.Column(
            "required_permission",
            sa.String(length=64),
            nullable=True,
        ),
        schema="public",
    )
    op.execute(
        sa.text(
            """
            UPDATE public.approval_requests
            SET required_permission = CASE
                WHEN assigned_role = 'ComplianceReviewer' THEN :high_perm
                ELSE :std_perm
            END
            WHERE required_permission IS NULL
            """
        ).bindparams(
            high_perm=PermissionCode.APPROVAL_RISK_HIGH.value,
            std_perm=PermissionCode.APPROVAL_TICKET_STANDARD.value,
        )
    )
    op.alter_column(
        "approval_requests",
        "required_permission",
        existing_type=sa.String(length=64),
        nullable=False,
        server_default=sa.text(f"'{PermissionCode.APPROVAL_TICKET_STANDARD.value}'"),
        schema="public",
    )
    op.create_index(
        "ix_approval_requests_status_perm_due",
        "approval_requests",
        ["status", "required_permission", "due_at"],
        unique=False,
        schema="public",
    )

    # 8. 幂等初始化标准权限码字典、3 个内置角色及其默认权限包（三权分立）
    bind = op.get_bind()
    now = datetime.now(tz=UTC)
    for perm in STANDARD_PERMISSION_DEFINITIONS:
        bind.execute(
            sa.text(
                """
                INSERT INTO public.permissions (
                    code, category, name, description, is_builtin, created_at
                )
                VALUES (:code, :category, :name, :description, :is_builtin, :created_at)
                ON CONFLICT (code) DO NOTHING
                """
            ),
            {
                "code": perm.code,
                "category": perm.category,
                "name": perm.name,
                "description": perm.description,
                "is_builtin": perm.is_builtin,
                "created_at": now,
            },
        )
    for role in _LEGACY_ROLE_DEFINITIONS:
        bind.execute(
            sa.text(
                """
                INSERT INTO public.roles (
                    id, code, name, description, is_builtin, created_at, updated_at
                )
                VALUES (:id, :code, :name, :description, :is_builtin, :now, :now)
                ON CONFLICT (code) DO NOTHING
                """
            ),
            {
                "id": role.id,
                "code": role.code,
                "name": role.name,
                "description": role.description,
                "is_builtin": role.is_builtin,
                "now": now,
            },
        )
        for perm_code in role.permission_codes:
            bind.execute(
                sa.text(
                    """
                    INSERT INTO public.role_permissions (role_id, permission_code, created_at)
                    SELECT r.id, :permission_code, :now
                    FROM public.roles r
                    WHERE r.code = :role_code
                    ON CONFLICT (role_id, permission_code) DO NOTHING
                    """
                ),
                {
                    "role_code": role.code,
                    "permission_code": perm_code,
                    "now": now,
                },
            )

    # 9. 平滑回填存量员工账号的 staff_roles 与全局 all 级 staff_data_scopes
    bind.execute(
        sa.text(
            """
            INSERT INTO public.staff_roles (staff_id, role_id, created_at)
            SELECT sa.id, r.id, :now
            FROM public.staff_accounts sa
            INNER JOIN public.roles r ON r.code = sa.role
            WHERE NOT EXISTS (
                SELECT 1 FROM public.staff_roles sr WHERE sr.staff_id = sa.id
            )
            ON CONFLICT (staff_id, role_id) DO NOTHING
            """
        ),
        {"now": now},
    )
    bind.execute(
        sa.text(
            """
            INSERT INTO public.staff_data_scopes (
                id, staff_id, scope_type, client_id, site_id, created_at
            )
            SELECT 'SDS-INIT-' || md5(sa.id), sa.id, 'all', NULL, NULL, :now
            FROM public.staff_accounts sa
            WHERE NOT EXISTS (
                SELECT 1 FROM public.staff_data_scopes sds WHERE sds.staff_id = sa.id
            )
            ON CONFLICT DO NOTHING
            """
        ),
        {"now": now},
    )


def downgrade() -> None:
    op.drop_index(
        "ix_approval_requests_status_perm_due",
        table_name="approval_requests",
        schema="public",
    )
    op.drop_column("approval_requests", "required_permission", schema="public")

    op.drop_constraint(
        "ck_staff_accounts_role",
        "staff_accounts",
        type_="check",
        schema="public",
    )
    # 清理无法满足旧两角色约束的账号记录以保证降级可执行
    op.execute(
        sa.text(
            "DELETE FROM public.staff_accounts "
            "WHERE role NOT IN ('CaseSpecialist', 'ComplianceReviewer')"
        )
    )
    op.create_check_constraint(
        "ck_staff_accounts_role",
        "staff_accounts",
        "role IN ('CaseSpecialist', 'ComplianceReviewer')",
        schema="public",
    )
    op.drop_constraint(
        "ck_staff_accounts_auth_version",
        "staff_accounts",
        type_="check",
        schema="public",
    )
    op.drop_column("staff_accounts", "must_change_password", schema="public")
    op.drop_column("staff_accounts", "auth_version", schema="public")

    op.drop_index(
        "uq_staff_data_scopes_site",
        table_name="staff_data_scopes",
        schema="public",
    )
    op.drop_index(
        "uq_staff_data_scopes_client",
        table_name="staff_data_scopes",
        schema="public",
    )
    op.drop_index(
        "uq_staff_data_scopes_all",
        table_name="staff_data_scopes",
        schema="public",
    )
    op.drop_index(
        "ix_staff_data_scopes_staff_id",
        table_name="staff_data_scopes",
        schema="public",
    )
    op.drop_table("staff_data_scopes", schema="public")

    op.drop_index("ix_staff_roles_role_id", table_name="staff_roles", schema="public")
    op.drop_table("staff_roles", schema="public")
    op.drop_table("role_permissions", schema="public")
    op.drop_index("ix_roles_code", table_name="roles", schema="public")
    op.drop_table("roles", schema="public")
    op.drop_index("ix_permissions_category", table_name="permissions", schema="public")
    op.drop_table("permissions", schema="public")
