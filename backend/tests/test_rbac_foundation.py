"""Spec 1B-T3 RBAC 权限底座、auth_version 实时失效、强制改密与安全审计测试。"""

from __future__ import annotations

import pytest

from wings.shared import (
    BUILTIN_ROLE_DEFINITIONS,
    STANDARD_PERMISSION_DEFINITIONS,
    ActorRole,
    DataScope,
    PermissionCode,
    resolve_required_permission_for_role,
)


def test_standard_permission_dictionary_and_builtin_roles_separation_of_duties() -> None:
    perm_codes = {item.code for item in STANDARD_PERMISSION_DEFINITIONS}
    expected_codes = {
        "workspace:use",
        "ledger:read",
        "approval:ticket:standard",
        "approval:risk:high",
        "work_item:reopen_amend",
        "approval:ledger:write",
        "compliance_rule:publish",
        "attachment:view_original",
        "admin:staff:manage",
        "admin:role:manage",
        "admin:data_scope:manage",
        "admin:audit:read",
    }
    assert expected_codes.issubset(perm_codes)
    assert perm_codes == {code.value for code in PermissionCode}

    roles_by_code = {role.code: role for role in BUILTIN_ROLE_DEFINITIONS}
    assert set(roles_by_code.keys()) == {
        "CaseSpecialist",
        "ComplianceReviewer",
        "SystemAdmin",
    }
    for role in BUILTIN_ROLE_DEFINITIONS:
        assert role.is_builtin is True

    # 三权分立：SystemAdmin 默认仅持治理权限，不含一线业务审批权
    admin_perms = set(roles_by_code["SystemAdmin"].permission_codes)
    assert admin_perms == {
        PermissionCode.ADMIN_STAFF_MANAGE.value,
        PermissionCode.ADMIN_ROLE_MANAGE.value,
        PermissionCode.ADMIN_DATA_SCOPE_MANAGE.value,
        PermissionCode.ADMIN_AUDIT_READ.value,
    }
    assert PermissionCode.APPROVAL_TICKET_STANDARD.value not in admin_perms
    assert PermissionCode.APPROVAL_RISK_HIGH.value not in admin_perms

    # 处置专员覆盖工作空间与常规工单审批
    cs_perms = set(roles_by_code["CaseSpecialist"].permission_codes)
    assert PermissionCode.WORKSPACE_USE.value in cs_perms
    assert PermissionCode.LEDGER_READ.value in cs_perms
    assert PermissionCode.APPROVAL_TICKET_STANDARD.value in cs_perms
    assert PermissionCode.APPROVAL_RISK_HIGH.value not in cs_perms
    assert PermissionCode.ADMIN_STAFF_MANAGE.value not in cs_perms

    # 风控审核员覆盖高危审批、重开更正及预置高敏权限码
    cr_perms = set(roles_by_code["ComplianceReviewer"].permission_codes)
    assert PermissionCode.APPROVAL_RISK_HIGH.value in cr_perms
    assert PermissionCode.WORK_ITEM_REOPEN_AMEND.value in cr_perms
    assert PermissionCode.APPROVAL_LEDGER_WRITE.value in cr_perms
    assert PermissionCode.COMPLIANCE_RULE_PUBLISH.value in cr_perms
    assert PermissionCode.ATTACHMENT_VIEW_ORIGINAL.value in cr_perms
    assert PermissionCode.ADMIN_STAFF_MANAGE.value not in cr_perms

    assert (
        resolve_required_permission_for_role(ActorRole.CASE_SPECIALIST)
        is PermissionCode.APPROVAL_TICKET_STANDARD
    )
    assert (
        resolve_required_permission_for_role(ActorRole.COMPLIANCE_REVIEWER)
        is PermissionCode.APPROVAL_RISK_HIGH
    )
    assert (
        resolve_required_permission_for_role("ComplianceReviewer")
        is PermissionCode.APPROVAL_RISK_HIGH
    )


def test_data_scope_immutable_coverage_rules() -> None:
    # 1. 全局视野覆盖任意企业与站点
    all_scope = DataScope.all_access()
    assert all_scope.is_all is True
    assert all_scope.client_ids == frozenset()
    assert all_scope.site_ids == frozenset()
    assert all_scope.covers("CL-SH-001", "SITE-SH-001") is True
    assert all_scope.covers(None, None) is True

    # 2. 企业级授权动态覆盖该企业下已有与未来新增站点
    client_scope = DataScope.from_grants([("client", "CL-SH-001", None)])
    assert client_scope.is_all is False
    assert client_scope.covers("CL-SH-001", "SITE-SH-001") is True
    assert client_scope.covers("CL-SH-001", "SITE-FUTURE-999") is True
    assert client_scope.covers("CL-BJ-002", "SITE-BJ-001") is False
    assert client_scope.covers(None, None) is False

    # 3. 站点级授权精确匹配站点，不越权到同企业其他站点
    site_scope = DataScope.from_grants([("site", "CL-SH-001", "SITE-SH-002")])
    assert site_scope.covers("CL-SH-001", "SITE-SH-002") is True
    assert site_scope.covers("CL-SH-001", "SITE-SH-001") is False
    assert site_scope.covers(None, "SITE-SH-002") is True

    # 4. 混合授权取并集；包含 all 时归一化为全局视野
    union_scope = DataScope.from_grants(
        [
            ("client", "CL-SH-001", None),
            ("site", "CL-BJ-002", "SITE-BJ-009"),
        ]
    )
    assert union_scope.covers("CL-SH-001", "SITE-ANY") is True
    assert union_scope.covers("CL-BJ-002", "SITE-BJ-009") is True
    assert union_scope.covers("CL-BJ-002", "SITE-BJ-001") is False
    assert union_scope.to_summary_dict() == {
        "is_all": False,
        "client_ids": ["CL-SH-001"],
        "site_ids": ["SITE-BJ-009"],
    }

    normalized_all = DataScope.from_grants(
        [("all", None, None), ("client", "CL-SH-001", None)]
    )
    assert normalized_all.is_all is True
    assert normalized_all.client_ids == frozenset()

    # 5. 空数据域拒绝一切访问；值对象不可变
    empty_scope = DataScope.empty()
    assert empty_scope.is_empty is True
    assert empty_scope.covers("CL-SH-001", "SITE-SH-001") is False
    with pytest.raises(AttributeError):
        empty_scope.is_all = True  # type: ignore[misc]


async def test_security_audit_service_persists_four_categories_redacts_pii_and_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    import json
    import logging
    import os
    import uuid

    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from wings.api.bootstrap import run_serialized_migrations
    from wings.delivery_and_audit import (
        EVENT_SECURITY_ACCESS_DENIED,
        EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED,
        EVENT_SECURITY_BULK_QUERY,
        EVENT_SECURITY_PERMISSION_CHANGED,
        AuditEventRecord,
        SecurityAuditCategory,
        SecurityAuditService,
    )

    db_url = os.environ["DATABASE_URL"]
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=False)
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    service = SecurityAuditService()
    suffix = uuid.uuid4().hex[:8]
    target_staff = f"STAFF-AUDIT-{suffix}"

    try:
        # alembic fileConfig 会重建 root logger handler，因此在迁移完成后挂接专用捕获器
        captured_records: list[logging.LogRecord] = []

        class _CaptureHandler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                captured_records.append(record)

        sec_logger = logging.getLogger("wings.security.audit")
        capture_handler = _CaptureHandler()
        sec_logger.addHandler(capture_handler)
        prev_level = sec_logger.level
        sec_logger.setLevel(logging.WARNING)
        try:
            async with session_factory() as session, session.begin():
                ev1 = await service.record_permission_change(
                    session,
                    actor_staff_id="STAFF-ADMIN-001",
                    actor_role="SystemAdmin",
                    action="staff_updated",
                    target_type="StaffAccount",
                    target_id=target_staff,
                    before={
                        "roles": ["CaseSpecialist"],
                        "phone": "13800009999",
                        "password_hash": "pbkdf2_sha256$secret-old",
                    },
                    after={
                        "roles": ["CaseSpecialist", "ComplianceReviewer"],
                        "phone": "13900008888",
                        "password_hash": "pbkdf2_sha256$secret-new",
                    },
                    reason="调岗兼任风控审核",
                )
                ev2 = await service.record_bulk_data_query(
                    session,
                    actor_staff_id="STAFF-CS-001",
                    actor_role="CaseSpecialist",
                    tool_name="list_settlement_batch_items",
                    query_criteria={"batch_code": f"BATCH-{suffix}", "note": "含手机13800001111"},
                    data_scope_summary=DataScope.restricted(
                        client_ids=["CL-SH-001"]
                    ).to_summary_dict(),
                    result_count=42,
                )
                ev3 = await service.record_attachment_original_view(
                    session,
                    actor_staff_id="STAFF-CR-001",
                    actor_role="ComplianceReviewer",
                    attachment_id=f"ATT-{suffix}",
                    entity_type="Ticket",
                    entity_id=f"TKT-{suffix}",
                    purpose="核验合同原件签字",
                )
                ev4 = await service.record_access_denied(
                    session,
                    actor_staff_id="STAFF-CS-001",
                    actor_role="CaseSpecialist",
                    resource_type="WorkThread",
                    resource_id=f"WT-{suffix}",
                    reason="越权访问未授权用工企业数据",
                    required_permission=PermissionCode.APPROVAL_RISK_HIGH.value,
                    data_scope_summary=DataScope.restricted(
                        site_ids=["SITE-SH-001"]
                    ).to_summary_dict(),
                )
                created_ids = [ev1.id, ev2.id, ev3.id, ev4.id]
        finally:
            sec_logger.removeHandler(capture_handler)
            sec_logger.setLevel(prev_level)
        del caplog

        async with session_factory() as session:
            rows = (
                await session.scalars(
                    select(AuditEventRecord)
                    .where(AuditEventRecord.id.in_(created_ids))
                )
            ).all()
            by_type = {row.event_type: row for row in rows}
            assert set(by_type.keys()) == {
                EVENT_SECURITY_PERMISSION_CHANGED,
                EVENT_SECURITY_BULK_QUERY,
                EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED,
                EVENT_SECURITY_ACCESS_DENIED,
            }

            perm_ev = by_type[EVENT_SECURITY_PERMISSION_CHANGED]
            assert perm_ev.high_signal_tag == SecurityAuditCategory.PERMISSION_CHANGE.value
            assert perm_ev.payload["actor_staff_id"] == "STAFF-ADMIN-001"
            assert perm_ev.payload["field_diff"]["roles"] == {
                "before": ["CaseSpecialist"],
                "after": ["CaseSpecialist", "ComplianceReviewer"],
            }
            serialized_perm = json.dumps(perm_ev.payload, ensure_ascii=False)
            assert "13800009999" not in serialized_perm
            assert "13900008888" not in serialized_perm
            assert "secret-old" not in serialized_perm
            assert "secret-new" not in serialized_perm

            bulk_ev = by_type[EVENT_SECURITY_BULK_QUERY]
            assert bulk_ev.high_signal_tag == SecurityAuditCategory.BULK_DATA_QUERY.value
            assert bulk_ev.payload["result_count"] == 42
            assert "13800001111" not in json.dumps(bulk_ev.payload, ensure_ascii=False)

            att_ev = by_type[EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED]
            assert (
                att_ev.high_signal_tag == SecurityAuditCategory.ATTACHMENT_ORIGINAL_VIEW.value
            )
            assert att_ev.payload["attachment_id"] == f"ATT-{suffix}"

            denied_ev = by_type[EVENT_SECURITY_ACCESS_DENIED]
            assert denied_ev.high_signal_tag == SecurityAuditCategory.ACCESS_DENIED.value
            assert (
                denied_ev.payload["required_permission"]
                == PermissionCode.APPROVAL_RISK_HIGH.value
            )

        # 验证 4 条结构化 JSON 安全告警日志均已输出且不含原始 PII / 密码
        security_logs = [
            json.loads(record.getMessage())
            for record in captured_records
            if record.name == "wings.security.audit"
        ]
        assert len(security_logs) == 4
        assert {entry["event_type"] for entry in security_logs} == {
            EVENT_SECURITY_PERMISSION_CHANGED,
            EVENT_SECURITY_BULK_QUERY,
            EVENT_SECURITY_ATTACHMENT_ORIGINAL_VIEWED,
            EVENT_SECURITY_ACCESS_DENIED,
        }
        joined_logs = "\n".join(record.getMessage() for record in captured_records)
        assert "13800009999" not in joined_logs
        assert "13800001111" not in joined_logs
        assert "secret-old" not in joined_logs
    finally:
        await engine.dispose()


def test_migration_0015_creates_rbac_tables_constraints_and_backfills_legacy_rows() -> None:
    import os
    import uuid
    from datetime import UTC, datetime, timedelta

    import psycopg
    from alembic import command
    from alembic.config import Config as AlembicConfig

    from wings.api.bootstrap import (
        resolve_alembic_ini_path,
        run_serialized_migrations,
        to_sqlalchemy_psycopg_url,
        to_sync_psycopg_dsn,
    )

    db_url = os.environ["DATABASE_URL"]
    sync_dsn = to_sync_psycopg_dsn(db_url)
    alembic_cfg = AlembicConfig(str(resolve_alembic_ini_path()))
    alembic_cfg.set_main_option("sqlalchemy.url", to_sqlalchemy_psycopg_url(db_url))

    # 确保先处于最新版本再验证一次降级到 0014 后平滑升级与存量回填
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=False)
    command.downgrade(alembic_cfg, "20260401_0014")

    suffix = uuid.uuid4().hex[:8]
    legacy_cs_id = f"STAFF-LEG-CS-{suffix}"
    legacy_cr_id = f"STAFF-LEG-CR-{suffix}"
    plan_cs_id = f"DP-LEG-CS-{suffix}"
    plan_cr_id = f"DP-LEG-CR-{suffix}"
    apr_cs_id = f"APR-LEG-CS-{suffix}"
    apr_cr_id = f"APR-LEG-CR-{suffix}"
    now = datetime.now(tz=UTC)

    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute(
            """
            INSERT INTO public.staff_accounts (
                id, email, phone, display_name, role,
                password_hash, is_active, created_at, updated_at
            )
            VALUES
                (%s, %s, %s, '旧专员', 'CaseSpecialist', 'pbkdf2_sha256$1$aa$bb', true, %s, %s),
                (%s, %s, %s, '旧风控', 'ComplianceReviewer', 'pbkdf2_sha256$1$aa$bb', true, %s, %s)
            """,
            (
                legacy_cs_id,
                f"legacy-cs-{suffix}@wings-hr.cn",
                f"137{uuid.uuid4().int % 100000000:08d}",
                now,
                now,
                legacy_cr_id,
                f"legacy-cr-{suffix}@wings-hr.cn",
                f"136{uuid.uuid4().int % 100000000:08d}",
                now,
                now,
            ),
        )
        for plan_id, apr_id, role_name in (
            (plan_cs_id, apr_cs_id, "CaseSpecialist"),
            (plan_cr_id, apr_cr_id, "ComplianceReviewer"),
        ):
            conn.execute(
                """
                INSERT INTO public.disposition_plans (
                    id, entity_type, entity_id, turn_no, risk_level, intent,
                    summary, proposed_reply, evidence_citations, reconcile_action,
                    guardrail_reasons, auto_closable, idempotency_key, created_at
                ) VALUES (
                    %s, 'Ticket', %s, 1, 'medium', 'legacy', 's', 'r',
                    '[]'::jsonb, NULL, '[]'::jsonb, false, %s, %s
                )
                """,
                (plan_id, f"TKT-{plan_id}", f"dp-{plan_id}", now),
            )
            conn.execute(
                """
                INSERT INTO public.approval_requests (
                    id, entity_type, entity_id, turn_no, disposition_plan_id,
                    status, risk_level, assigned_role, due_at, guardrail_reasons,
                    has_new_pending_message, idempotency_key, created_at, updated_at
                ) VALUES (
                    %s, 'Ticket', %s, 1, %s, 'pending', 'medium',
                    %s, %s, '[]'::jsonb, false, %s, %s, %s
                )
                """,
                (
                    apr_id,
                    f"TKT-{plan_id}",
                    plan_id,
                    role_name,
                    now + timedelta(hours=24),
                    f"ar-{apr_id}",
                    now,
                    now,
                ),
            )

    # 执行两次升级+种子以验证幂等性
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    with psycopg.connect(sync_dsn) as conn:
        rev = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev is not None and rev[0] >= "20260401_0015"

        # 5 张新表存在
        tables = {
            row[0]
            for row in conn.execute(
                """
                SELECT table_name FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name IN (
                    'permissions', 'roles', 'role_permissions',
                    'staff_roles', 'staff_data_scopes'
                  )
                """
            ).fetchall()
        }
        assert tables == {
            "permissions",
            "roles",
            "role_permissions",
            "staff_roles",
            "staff_data_scopes",
        }

        # 12 项标准权限码 & 3 个内置角色
        perm_count = conn.execute("SELECT count(*) FROM public.permissions").fetchone()
        assert perm_count is not None and perm_count[0] >= 12

        builtin_roles = dict(
            conn.execute("SELECT code, is_builtin FROM public.roles").fetchall()
        )
        assert builtin_roles["CaseSpecialist"] is True
        assert builtin_roles["ComplianceReviewer"] is True
        assert builtin_roles["SystemAdmin"] is True

        # 存量账号平滑回填 auth_version / must_change_password / staff_roles / all scope
        for staff_id, expected_role in (
            (legacy_cs_id, "CaseSpecialist"),
            (legacy_cr_id, "ComplianceReviewer"),
        ):
            acc = conn.execute(
                "SELECT auth_version, must_change_password "
                "FROM public.staff_accounts WHERE id = %s",
                (staff_id,),
            ).fetchone()
            assert acc == (1, False)

            roles = [
                r[0]
                for r in conn.execute(
                    """
                    SELECT ro.code FROM public.staff_roles sr
                    JOIN public.roles ro ON ro.id = sr.role_id
                    WHERE sr.staff_id = %s
                    """,
                    (staff_id,),
                ).fetchall()
            ]
            assert roles == [expected_role]

            scopes = conn.execute(
                "SELECT scope_type, client_id, site_id "
                "FROM public.staff_data_scopes WHERE staff_id = %s",
                (staff_id,),
            ).fetchall()
            assert scopes == [("all", None, None)]

        # approval_requests.required_permission 已回填
        backfilled = dict(
            conn.execute(
                "SELECT id, required_permission FROM public.approval_requests WHERE id IN (%s, %s)",
                (apr_cs_id, apr_cr_id),
            ).fetchall()
        )
        assert backfilled[apr_cs_id] == PermissionCode.APPROVAL_TICKET_STANDARD.value
        assert backfilled[apr_cr_id] == PermissionCode.APPROVAL_RISK_HIGH.value

        # 默认 SystemAdmin 种子账号就绪且持有 SystemAdmin 角色
        admin_row = conn.execute(
            "SELECT email, role, is_active, auth_version, must_change_password "
            "FROM public.staff_accounts WHERE id = 'STAFF-ADMIN-001'"
        ).fetchone()
        assert admin_row == ("admin@wings-hr.cn", "SystemAdmin", True, 1, False)

        # 检查约束：all 不得带 client_id，client 不得缺 client_id，重复 all 被部分唯一索引拒绝
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                """
                INSERT INTO public.staff_data_scopes (
                    id, staff_id, scope_type, client_id, site_id, created_at
                )
                VALUES (%s, %s, 'all', 'CL-BAD', NULL, %s)
                """,
                (f"SDS-BAD1-{suffix}", legacy_cs_id, now),
            )
        conn.rollback()
        with pytest.raises(psycopg.errors.CheckViolation):
            conn.execute(
                """
                INSERT INTO public.staff_data_scopes (
                    id, staff_id, scope_type, client_id, site_id, created_at
                )
                VALUES (%s, %s, 'client', NULL, NULL, %s)
                """,
                (f"SDS-BAD2-{suffix}", legacy_cs_id, now),
            )
        conn.rollback()
        with pytest.raises(psycopg.errors.UniqueViolation):
            conn.execute(
                """
                INSERT INTO public.staff_data_scopes (
                    id, staff_id, scope_type, client_id, site_id, created_at
                )
                VALUES (%s, %s, 'all', NULL, NULL, %s)
                """,
                (f"SDS-DUP-{suffix}", legacy_cs_id, now),
            )
        conn.rollback()
        # 清理测试创建的脏数据
        conn.execute(
            "DELETE FROM public.approval_requests WHERE id IN (%s, %s)",
            (apr_cs_id, apr_cr_id),
        )
        conn.execute(
            "DELETE FROM public.disposition_plans WHERE id IN (%s, %s)",
            (plan_cs_id, plan_cr_id),
        )
        conn.execute(
            "DELETE FROM public.staff_accounts WHERE id IN (%s, %s)",
            (legacy_cs_id, legacy_cr_id),
        )
        conn.commit()


async def test_multi_role_permission_aggregation_and_realtime_auth_version_revocation() -> None:
    import os
    import uuid
    from datetime import UTC, datetime

    import httpx
    from sqlalchemy import delete, update
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from wings.api.app import create_app
    from wings.api.auth import create_session_token
    from wings.api.bootstrap import run_serialized_migrations
    from wings.api.config import AppSettings
    from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
    from wings.platform.workspace import (
        RolePermissionRecord,
        RoleRecord,
        StaffAccount,
        StaffDataScopeRecord,
        StaffPrincipal,
        StaffRoleRecord,
        hash_password,
    )

    db_url = os.environ["DATABASE_URL"]
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    adapter = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        use_fake_provider=True,
        frontend_dist_dir=None,
    )
    app = create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
    )

    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    custom_role_id = f"ROLE-CUSTOM-{suffix}"
    custom_role_code = f"LedgerAuditor_{suffix}"
    staff_id = f"STAFF-MULTI-{suffix}"
    email = f"multi-{suffix}@wings-hr.cn"
    now = datetime.now(tz=UTC)

    try:
        async with session_factory() as session, session.begin():
            session.add(
                RoleRecord(
                    id=custom_role_id,
                    code=custom_role_code,
                    name="台账核查员",
                    description="自定义角色",
                    is_builtin=False,
                    created_at=now,
                    updated_at=now,
                )
            )
            session.add(
                StaffAccount(
                    id=staff_id,
                    email=email,
                    phone=None,
                    display_name="双角专员",
                    role="CaseSpecialist",
                    password_hash=hash_password("InitPass#123"),
                    is_active=True,
                    auth_version=1,
                    must_change_password=False,
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            session.add(
                RolePermissionRecord(
                    role_id=custom_role_id,
                    permission_code=PermissionCode.APPROVAL_LEDGER_WRITE.value,
                    created_at=now,
                )
            )
            session.add(
                StaffRoleRecord(
                    staff_id=staff_id,
                    role_id="ROLE-CASE-SPECIALIST",
                    created_at=now,
                )
            )
            session.add(
                StaffRoleRecord(
                    staff_id=staff_id,
                    role_id=custom_role_id,
                    created_at=now,
                )
            )
            session.add_all(
                [
                    StaffDataScopeRecord(
                        id=f"SDS-C-{suffix}",
                        staff_id=staff_id,
                        scope_type="client",
                        client_id="CL-SH-001",
                        site_id=None,
                        created_at=now,
                    ),
                    StaffDataScopeRecord(
                        id=f"SDS-S-{suffix}",
                        staff_id=staff_id,
                        scope_type="site",
                        client_id="CL-BJ-002",
                        site_id="SITE-BJ-002",
                        created_at=now,
                    ),
                ]
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            login_resp = await client.post(
                "/api/v1/auth/login",
                json={"account": email, "password": "InitPass#123"},
            )
            assert login_resp.status_code == 200
            profile = login_resp.json()
            assert profile["id"] == staff_id
            assert profile["role"] == "CaseSpecialist"
            assert profile["roles"] == sorted(["CaseSpecialist", custom_role_code])
            assert PermissionCode.WORKSPACE_USE.value in profile["permissions"]
            assert PermissionCode.APPROVAL_TICKET_STANDARD.value in profile["permissions"]
            assert PermissionCode.APPROVAL_LEDGER_WRITE.value in profile["permissions"]
            assert profile["data_scope"] == {
                "is_all": False,
                "client_ids": ["CL-SH-001"],
                "site_ids": ["SITE-BJ-002"],
            }
            assert profile["must_change_password"] is False
            token_v1 = login_resp.cookies["wings_session"]

            # 1. 不重新登录，即时修改数据库数据域 -> 下一次 /me 立即返回新边界
            async with session_factory() as session, session.begin():
                await session.execute(
                    delete(StaffDataScopeRecord).where(StaffDataScopeRecord.staff_id == staff_id)
                )
                session.add(
                    StaffDataScopeRecord(
                        id=f"SDS-NEW-{suffix}",
                        staff_id=staff_id,
                        scope_type="site",
                        client_id="CL-SH-001",
                        site_id="SITE-SH-009",
                        created_at=now,
                    )
                )

            me_after_scope = await client.get("/api/v1/auth/me")
            assert me_after_scope.status_code == 200
            assert me_after_scope.json()["data_scope"] == {
                "is_all": False,
                "client_ids": [],
                "site_ids": ["SITE-SH-009"],
            }

            # 2. 递增 auth_version -> 旧 Cookie 和 Bearer Token 立即返回 401
            async with session_factory() as session, session.begin():
                await session.execute(
                    update(StaffAccount)
                    .where(StaffAccount.id == staff_id)
                    .values(auth_version=2)
                )

            assert (await client.get("/api/v1/auth/me")).status_code == 401
            assert (
                await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {token_v1}"},
                )
            ).status_code == 401

            # 2b. 伪造缺少 av 声明的旧版签名令牌被拒绝（401）
            import base64
            import hashlib
            import hmac
            import json
            from datetime import timedelta

            legacy_payload = {
                "sub": staff_id,
                "role": "CaseSpecialist",
                "exp": int((datetime.now(tz=UTC) + timedelta(hours=1)).timestamp()),
            }
            legacy_b64 = (
                base64.urlsafe_b64encode(
                    json.dumps(legacy_payload, separators=(",", ":"), sort_keys=True).encode(
                        "utf-8"
                    )
                )
                .rstrip(b"=")
                .decode("ascii")
            )
            legacy_sig = (
                base64.urlsafe_b64encode(
                    hmac.new(
                        settings.effective_session_secret.encode("utf-8"),
                        legacy_b64.encode("ascii"),
                        hashlib.sha256,
                    ).digest()
                )
                .rstrip(b"=")
                .decode("ascii")
            )
            legacy_token = f"wings_sess.{legacy_b64}.{legacy_sig}"
            assert (
                await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {legacy_token}"},
                )
            ).status_code == 401

            # 3. 停用账号 -> 即便 auth_version 匹配也立即返回 401
            fresh_token = create_session_token(
                StaffPrincipal(
                    id=staff_id,
                    email=email,
                    phone=None,
                    display_name="双角专员",
                    auth_version=2,
                    primary_role="CaseSpecialist",
                ),
                secret=settings.effective_session_secret,
                ttl_hours=1,
            )
            assert (
                await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {fresh_token}"},
                )
            ).status_code == 200

            async with session_factory() as session, session.begin():
                await session.execute(
                    update(StaffAccount)
                    .where(StaffAccount.id == staff_id)
                    .values(is_active=False)
                )
            assert (
                await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {fresh_token}"},
                )
            ).status_code == 401
    finally:
        async with session_factory() as session, session.begin():
            await session.execute(delete(StaffAccount).where(StaffAccount.id == staff_id))
            await session.execute(delete(RoleRecord).where(RoleRecord.id == custom_role_id))
        await engine.dispose()


async def test_must_change_password_gate_and_change_password_endpoint() -> None:
    import os
    import uuid
    from datetime import UTC, datetime

    import httpx
    from sqlalchemy import delete, select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from sqlalchemy.pool import NullPool

    from wings.api.app import create_app
    from wings.api.bootstrap import run_serialized_migrations
    from wings.api.config import AppSettings
    from wings.delivery_and_audit import EVENT_SECURITY_PERMISSION_CHANGED, AuditEventRecord
    from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
    from wings.platform.workspace import (
        StaffAccount,
        StaffDataScopeRecord,
        StaffRoleRecord,
        hash_password,
    )

    db_url = os.environ["DATABASE_URL"]
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    adapter = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        use_fake_provider=True,
        frontend_dist_dir=None,
    )
    app = create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
    )

    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    staff_id = f"STAFF-TEMP-{suffix}"
    email = f"temp-{suffix}@wings-hr.cn"
    now = datetime.now(tz=UTC)

    try:
        async with session_factory() as session, session.begin():
            session.add(
                StaffAccount(
                    id=staff_id,
                    email=email,
                    phone=None,
                    display_name="新入职专员",
                    role="CaseSpecialist",
                    password_hash=hash_password("TempPass#123"),
                    is_active=True,
                    auth_version=1,
                    must_change_password=True,
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            session.add(
                StaffRoleRecord(
                    staff_id=staff_id,
                    role_id="ROLE-CASE-SPECIALIST",
                    created_at=now,
                )
            )
            session.add(
                StaffDataScopeRecord(
                    id=f"SDS-TEMP-{suffix}",
                    staff_id=staff_id,
                    scope_type="all",
                    client_id=None,
                    site_id=None,
                    created_at=now,
                )
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            login_resp = await client.post(
                "/api/v1/auth/login",
                json={"account": email, "password": "TempPass#123"},
            )
            assert login_resp.status_code == 200
            assert login_resp.json()["must_change_password"] is True
            old_token = login_resp.cookies["wings_session"]

            # 白名单 /me 放行
            me_resp = await client.get("/api/v1/auth/me")
            assert me_resp.status_code == 200
            assert me_resp.json()["must_change_password"] is True

            # 非白名单端点拦截 -> 403 + password_change_required
            blocked_resp = await client.get("/api/v1/workspace/threads")
            assert blocked_resp.status_code == 403
            assert blocked_resp.json()["code"] == "password_change_required"

            # HITL 审批 / 人工接管 / 重开更正端点同样必须受强制改密门禁拦截
            for path, payload in (
                ("/api/v1/approvals/APR-ANY/actions", {"action": "approve"}),
                (
                    "/api/v1/entities/Ticket/TKT-ANY/takeover-reply",
                    {"content": "接管回复"},
                ),
                (
                    "/api/v1/entities/Ticket/TKT-ANY/reopen-amend",
                    {"reason": "重开原因", "amended_reply": "更正回复"},
                ),
            ):
                hitl_blocked = await client.post(path, json=payload)
                assert hitl_blocked.status_code == 403, f"{path}: {hitl_blocked.text}"
                assert hitl_blocked.json()["code"] == "password_change_required"

            # 旧密码错误 -> 400
            bad_old = await client.post(
                "/api/v1/auth/change-password",
                json={"current_password": "WrongOld#999", "new_password": "NewStrong#456"},
            )
            assert bad_old.status_code == 400

            # 改密成功 -> 清零标记、递增 auth_version 并下发新 Cookie
            ok_change = await client.post(
                "/api/v1/auth/change-password",
                json={"current_password": "TempPass#123", "new_password": "NewStrong#456"},
            )
            assert ok_change.status_code == 200
            assert ok_change.json()["must_change_password"] is False

            # 旧会话令牌立即失效（401）
            assert (
                await client.get(
                    "/api/v1/auth/me",
                    headers={"Authorization": f"Bearer {old_token}"},
                )
            ).status_code == 401

            # 新会话 Cookie 正常访问工作空间
            threads_resp = await client.get("/api/v1/workspace/threads")
            assert threads_resp.status_code == 200

        async with session_factory() as session:
            audit_rows = (
                await session.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.entity_type == "StaffAccount",
                        AuditEventRecord.entity_id == staff_id,
                        AuditEventRecord.event_type == EVENT_SECURITY_PERMISSION_CHANGED,
                    )
                )
            ).all()
            assert len(audit_rows) == 1
            assert audit_rows[0].payload["field_diff"]["must_change_password"] == {
                "before": True,
                "after": False,
            }
            assert audit_rows[0].payload["field_diff"]["auth_version"] == {
                "before": 1,
                "after": 2,
            }
    finally:
        async with session_factory() as session, session.begin():
            await session.execute(delete(StaffAccount).where(StaffAccount.id == staff_id))
        await engine.dispose()


async def test_system_admin_default_seed_login_and_separation_of_duties() -> None:
    import os

    import httpx

    from wings.api.app import create_app
    from wings.api.bootstrap import run_serialized_migrations
    from wings.api.config import AppSettings
    from wings.model_gateway import FakeLLMProviderAdapter, ProviderName

    db_url = os.environ["DATABASE_URL"]
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=True)

    adapter = FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    app = create_app(
        AppSettings(
            app_env="local",
            database_url=db_url,
            use_fake_provider=True,
            frontend_dist_dir=None,
        ),
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        validate_gateway_on_startup=False,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        login_resp = await client.post(
            "/api/v1/auth/login",
            json={"account": "admin@wings-hr.cn", "password": "wings-admin-123"},
        )
        assert login_resp.status_code == 200
        body = login_resp.json()
        assert body["id"] == "STAFF-ADMIN-001"
        assert body["role"] == "SystemAdmin"
        assert body["roles"] == ["SystemAdmin"]
        assert set(body["permissions"]) == {
            PermissionCode.ADMIN_STAFF_MANAGE.value,
            PermissionCode.ADMIN_ROLE_MANAGE.value,
            PermissionCode.ADMIN_DATA_SCOPE_MANAGE.value,
            PermissionCode.ADMIN_AUDIT_READ.value,
        }

        # 三权分立：默认无一线业务审批权的 SystemAdmin 访问工作空间/审批被明确拒绝
        ws_resp = await client.get("/api/v1/workspace/threads")
        assert ws_resp.status_code == 403
        apr_resp = await client.post(
            "/api/v1/approvals/APR-ANY/actions",
            json={"action": "approve"},
        )
        assert apr_resp.status_code == 403



