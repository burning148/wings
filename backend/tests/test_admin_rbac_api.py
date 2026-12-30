"""Spec 1B-T5 权限与组织管理 API、防锁死不变量与安全审计台集成测试。"""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations
from wings.api.config import AppSettings
from wings.delivery_and_audit import (
    EVENT_SECURITY_ACCESS_DENIED,
    AuditEventRecord,
    SecurityAuditCategory,
)
from wings.domain_ledger import Client, Site
from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
from wings.platform.workspace import StaffAccount, hash_password
from wings.shared import PermissionCode


def _make_app() -> tuple[object, str]:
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
    return app, db_url


async def _login(client: httpx.AsyncClient, account: str, password: str) -> dict[str, object]:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_org_tree_and_admin_permission_and_password_gate() -> None:
    app, db_url = _make_app()
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    client_id = f"CL-T5-{suffix}"
    site_id = f"SITE-T5-{suffix}"
    forced_staff_id = f"STAFF-FORCE-{suffix}"
    forced_email = f"force-{suffix}@wings-hr.cn"
    now = datetime.now(tz=UTC)

    try:
        async with session_factory() as session, session.begin():
            session.add(
                Client(
                    id=client_id,
                    client_code=f"CODE-{suffix}",
                    name=f"测试企业-{suffix}",
                    industry="retail",
                    city_code="310100",
                    city_name="上海市",
                    legal_entity_name=f"测试法体-{suffix}",
                    tax_id=f"91310000{suffix[:8]}",
                    service_agreement_no=f"AGR-{suffix}",
                    contract_status="active",
                    settlement_cycle="weekly",
                    risk_tier="low",
                    historical_violation_count=0,
                    compliance_notes="",
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            session.add(
                Site(
                    id=site_id,
                    site_code=f"ST-{suffix}",
                    client_id=client_id,
                    name=f"测试门店-{suffix}",
                    city_code="310100",
                    city_name="上海市",
                    district="浦东新区",
                    hourly_rate_cny=25,
                    overtime_multiplier=1.5,
                    status="active",
                    created_at=now,
                )
            )
            session.add(
                StaffAccount(
                    id=forced_staff_id,
                    email=forced_email,
                    phone=None,
                    display_name="待改密管理员",
                    role="SystemAdmin",
                    password_hash=hash_password("TempPass#123"),
                    is_active=True,
                    auth_version=1,
                    must_change_password=True,
                    created_at=now,
                    updated_at=now,
                )
            )

        from wings.platform.workspace import StaffRoleRecord

        async with session_factory() as session, session.begin():
            session.add(
                StaffRoleRecord(
                    staff_id=forced_staff_id,
                    role_id="ROLE-SYSTEM-ADMIN",
                    created_at=now,
                )
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as client:
            # 1. 未登录访问 401
            assert (await client.get("/api/v1/admin/org-tree")).status_code == 401

            # 2. 待改密账号被强制改密门禁拦截返回 403 password_change_required
            await _login(client, forced_email, "TempPass#123")
            blocked_resp = await client.get("/api/v1/admin/org-tree")
            assert blocked_resp.status_code == 403
            assert blocked_resp.json()["code"] == "password_change_required"

            # 3. 无管理权限的一线处置专员越权访问返回 403 并写入 access_denied 审计事件
            await _login(client, "lin.xiao@wings-hr.cn", "wings-staff-123")
            denied_resp = await client.get("/api/v1/admin/org-tree")
            assert denied_resp.status_code == 403

            # 4. SystemAdmin 正常获取 Client -> Site 组织树
            await _login(client, "admin@wings-hr.cn", "wings-admin-123")
            ok_resp = await client.get("/api/v1/admin/org-tree")
            assert ok_resp.status_code == 200
            clients = ok_resp.json()["clients"]
            matched = [c for c in clients if c["id"] == client_id]
            assert len(matched) == 1
            assert matched[0]["name"] == f"测试企业-{suffix}"
            assert [s["id"] for s in matched[0]["sites"]] == [site_id]

        # 核验越权拦截已落盘不可变审计事件
        async with session_factory() as session:
            denied_events = (
                await session.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.event_type == EVENT_SECURITY_ACCESS_DENIED,
                        AuditEventRecord.entity_type == "AdminAPI",
                    )
                )
            ).all()
            matched_ev = [
                ev
                for ev in denied_events
                if ev.payload.get("actor_staff_id") == "STAFF-CS-001"
                and ev.payload.get("required_permission")
                == PermissionCode.ADMIN_DATA_SCOPE_MANAGE.value
            ]
            assert len(matched_ev) >= 1
            assert matched_ev[0].high_signal_tag == SecurityAuditCategory.ACCESS_DENIED.value
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_roles_and_permissions_crud_and_lockout_invariants() -> None:
    from wings.delivery_and_audit import EVENT_SECURITY_PERMISSION_CHANGED

    app, db_url = _make_app()
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    custom_code = f"OpsAuditor_{suffix}"

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as client:
            await _login(client, "admin@wings-hr.cn", "wings-admin-123")

            # 1. 权限码字典包含全部 12 项标准权限码
            perm_resp = await client.get("/api/v1/admin/permissions")
            assert perm_resp.status_code == 200
            perm_codes = {item["code"] for item in perm_resp.json()["items"]}
            assert {code.value for code in PermissionCode}.issubset(perm_codes)

            # 2. 角色列表包含 2 个内置角色
            roles_resp = await client.get("/api/v1/admin/roles")
            assert roles_resp.status_code == 200
            roles_by_code = {r["code"]: r for r in roles_resp.json()["items"]}
            assert {"Operator", "SystemAdmin"}.issubset(
                roles_by_code.keys()
            )
            assert roles_by_code["SystemAdmin"]["is_builtin"] is True
            assert roles_by_code["Operator"]["is_builtin"] is True
            assert roles_by_code["Operator"]["name"] == "运营专员"
            assert roles_by_code["SystemAdmin"]["name"] == "系统管理员"
            assert {r["code"] for r in roles_by_code.values() if r["is_builtin"]} == {
                "Operator", "SystemAdmin",
            }
            operator_permissions = set(roles_by_code["Operator"]["permission_codes"])
            admin_permissions = set(roles_by_code["SystemAdmin"]["permission_codes"])
            assert operator_permissions == {p for p in perm_codes if not p.startswith("admin:")}
            assert admin_permissions == {p for p in perm_codes if p.startswith("admin:")}

            # 3. 内置角色禁止删除
            for builtin_code in ("Operator", "SystemAdmin"):
                del_resp = await client.delete(
                    f"/api/v1/admin/roles/{roles_by_code[builtin_code]['id']}"
                )
                assert del_resp.status_code == 422

            # 4. 内置角色禁止修改编码
            rename_code_resp = await client.patch(
                f"/api/v1/admin/roles/{roles_by_code['Operator']['id']}",
                json={"code": "RenamedSpecialist"},
            )
            assert rename_code_resp.status_code == 422

            restrict_operator = await client.patch(
                f"/api/v1/admin/roles/{roles_by_code['Operator']['id']}",
                json={"permission_codes": [PermissionCode.WORKSPACE_USE.value]},
            )
            assert restrict_operator.status_code == 422

            # 5. SystemAdmin 角色禁止移除任一核心治理权限
            strip_admin_resp = await client.patch(
                f"/api/v1/admin/roles/{roles_by_code['SystemAdmin']['id']}",
                json={"permission_codes": [PermissionCode.ADMIN_STAFF_MANAGE.value]},
            )
            assert strip_admin_resp.status_code == 422

            # 6. 非法权限码拒绝创建
            bad_perm_resp = await client.post(
                "/api/v1/admin/roles",
                json={
                    "code": f"BadRole_{suffix}",
                    "name": "非法角色",
                    "description": "包含不存在权限码",
                    "permission_codes": ["not:exists:perm"],
                },
            )
            assert bad_perm_resp.status_code == 422

            # 7. 自定义角色完整增改删 + 重复编码拒绝
            create_resp = await client.post(
                "/api/v1/admin/roles",
                json={
                    "code": custom_code,
                    "name": "巡检审计员",
                    "description": "只读查证与审计查看",
                    "permission_codes": [
                        PermissionCode.WORKSPACE_USE.value,
                        PermissionCode.LEDGER_READ.value,
                    ],
                },
            )
            assert create_resp.status_code == 201, create_resp.text
            created = create_resp.json()
            role_id = created["id"]
            assert created["code"] == custom_code
            assert created["is_builtin"] is False
            assert created["permission_codes"] == [
                PermissionCode.LEDGER_READ.value,
                PermissionCode.WORKSPACE_USE.value,
            ]

            dup_resp = await client.post(
                "/api/v1/admin/roles",
                json={
                    "code": custom_code,
                    "name": "重复角色",
                    "permission_codes": [PermissionCode.WORKSPACE_USE.value],
                },
            )
            assert dup_resp.status_code == 409

            update_resp = await client.patch(
                f"/api/v1/admin/roles/{role_id}",
                json={
                    "name": "高级巡检审计员",
                    "permission_codes": [
                        PermissionCode.WORKSPACE_USE.value,
                        PermissionCode.ADMIN_AUDIT_READ.value,
                    ],
                    "reason": "补充审计查询权限",
                },
            )
            assert update_resp.status_code == 200
            updated = update_resp.json()
            assert updated["name"] == "高级巡检审计员"
            assert updated["permission_codes"] == [
                PermissionCode.ADMIN_AUDIT_READ.value,
                PermissionCode.WORKSPACE_USE.value,
            ]

            del_custom_resp = await client.delete(f"/api/v1/admin/roles/{role_id}")
            assert del_custom_resp.status_code == 204

        # 核验创建/更新/删除均写入带字段级 Diff 的 permission_change 审计事件
        async with session_factory() as session:
            events = (
                await session.scalars(
                    select(AuditEventRecord)
                    .where(
                        AuditEventRecord.event_type == EVENT_SECURITY_PERMISSION_CHANGED,
                        AuditEventRecord.entity_type == "Role",
                        AuditEventRecord.entity_id == role_id,
                    )
                    .order_by(AuditEventRecord.created_at.asc())
                )
            ).all()
            actions = [ev.payload["action"] for ev in events]
            assert actions == ["role_created", "role_updated", "role_deleted"]
            assert events[1].payload["field_diff"]["name"] == {
                "before": "巡检审计员",
                "after": "高级巡检审计员",
            }
            assert events[1].payload["field_diff"]["permission_codes"] == {
                "before": [
                    PermissionCode.LEDGER_READ.value,
                    PermissionCode.WORKSPACE_USE.value,
                ],
                "after": [
                    PermissionCode.ADMIN_AUDIT_READ.value,
                    PermissionCode.WORKSPACE_USE.value,
                ],
            }
            # 拒绝的内置角色变更不得写入虚假审计
            builtin_events = (
                await session.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.event_type == EVENT_SECURITY_PERMISSION_CHANGED,
                        AuditEventRecord.entity_type == "Role",
                        AuditEventRecord.entity_id == roles_by_code["SystemAdmin"]["id"],
                    )
                )
            ).all()
            assert builtin_events == []
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_staff_lifecycle_password_reset_revocation_and_role_in_use() -> None:
    import json

    from wings.delivery_and_audit import EVENT_SECURITY_PERMISSION_CHANGED

    app, db_url = _make_app()
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    client_id = f"CL-T5S-{suffix}"
    site_id = f"SITE-T5S-{suffix}"
    email = f"newbie-{suffix}@wings-hr.cn"
    phone = f"135{uuid.uuid4().int % 100000000:08d}"
    custom_code = f"TempReviewer_{suffix}"
    now = datetime.now(tz=UTC)

    try:
        async with session_factory() as session, session.begin():
            session.add(
                Client(
                    id=client_id,
                    client_code=f"CS-{suffix}",
                    name=f"员工测试企业-{suffix}",
                    industry="logistics",
                    city_code="310100",
                    city_name="上海市",
                    legal_entity_name=f"企业法体-{suffix}",
                    tax_id=f"91310000{suffix[:8]}",
                    service_agreement_no=f"AGRS-{suffix}",
                    contract_status="active",
                    settlement_cycle="weekly",
                    risk_tier="low",
                    historical_violation_count=0,
                    compliance_notes="",
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            session.add(
                Site(
                    id=site_id,
                    site_code=f"STS-{suffix}",
                    client_id=client_id,
                    name=f"员工测试站点-{suffix}",
                    city_code="310100",
                    city_name="上海市",
                    district="青浦区",
                    hourly_rate_cny=28,
                    overtime_multiplier=1.5,
                    status="active",
                    created_at=now,
                )
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as admin_client:
            await _login(admin_client, "admin@wings-hr.cn", "wings-admin-123")

            # 创建自定义角色以便验证多角色分配及绑定时禁删
            role_resp = await admin_client.post(
                "/api/v1/admin/roles",
                json={
                    "code": custom_code,
                    "name": "临时复核员",
                    "permission_codes": [PermissionCode.ADMIN_AUDIT_READ.value],
                },
            )
            assert role_resp.status_code == 201
            custom_role_id = role_resp.json()["id"]

            # 1. 新建员工：强制首登改密、多角色、初始数据域
            create_resp = await admin_client.post(
                "/api/v1/admin/staff",
                json={
                    "email": email,
                    "phone": phone,
                    "display_name": "新入职专员",
                    "initial_password": "InitSecret#123",
                    "role_codes": ["Operator", custom_code],
                    "data_scope": {
                        "is_all": False,
                        "client_ids": [client_id],
                        "site_ids": [site_id],
                    },
                    "reason": "入职开通",
                },
            )
            assert create_resp.status_code == 201, create_resp.text
            staff = create_resp.json()
            staff_id = staff["id"]
            assert staff["email"] == email
            assert staff["phone"] == phone
            assert staff["is_active"] is True
            assert staff["must_change_password"] is True
            assert staff["auth_version"] == 1
            assert staff["roles"] == sorted(["Operator", custom_code])
            assert staff["data_scope"] == {
                "is_all": False,
                "client_ids": [client_id],
                "site_ids": [site_id],
            }

            # 2. 列表搜索命中新建员工
            list_resp = await admin_client.get(f"/api/v1/admin/staff?q={suffix}")
            assert list_resp.status_code == 200
            assert list_resp.json()["total"] == 1
            assert list_resp.json()["items"][0]["id"] == staff_id

            # 3. 绑定员工的角色禁止直接删除
            del_bound_role = await admin_client.delete(f"/api/v1/admin/roles/{custom_role_id}")
            assert del_bound_role.status_code == 422

            # 4. 新员工登录 -> 被强制改密门禁拦截 -> 改密后正常访问
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
            ) as staff_client:
                login_data = await _login(staff_client, email, "InitSecret#123")
                assert login_data["must_change_password"] is True
                assert (await staff_client.get("/api/v1/workspace/threads")).status_code == 403

                chg_resp = await staff_client.post(
                    "/api/v1/auth/change-password",
                    json={
                        "current_password": "InitSecret#123",
                        "new_password": "StrongPass#456",
                    },
                )
                assert chg_resp.status_code == 200
                assert chg_resp.json()["must_change_password"] is False
                assert (await staff_client.get("/api/v1/auth/me")).status_code == 200

                # 5. 管理员编辑资料与角色（移除自定义角色）-> 下次请求立即生效（无需重登）
                edit_resp = await admin_client.patch(
                    f"/api/v1/admin/staff/{staff_id}",
                    json={
                        "display_name": "已转正专员",
                        "role_codes": ["Operator"],
                        "reason": "试用期角色调整",
                    },
                )
                assert edit_resp.status_code == 200
                assert edit_resp.json()["display_name"] == "已转正专员"
                assert edit_resp.json()["roles"] == ["Operator"]

                me_after_role = await staff_client.get("/api/v1/auth/me")
                assert me_after_role.status_code == 200
                assert me_after_role.json()["roles"] == ["Operator"]
                assert (
                    PermissionCode.ADMIN_AUDIT_READ.value
                    not in me_after_role.json()["permissions"]
                )

                # 解绑后自定义角色可删除
                assert (
                    await admin_client.delete(f"/api/v1/admin/roles/{custom_role_id}")
                ).status_code == 204

                # 6. 管理员重置密码 -> 递增 auth_version + 强制改密 -> 旧会话秒级 401
                reset_resp = await admin_client.post(
                    f"/api/v1/admin/staff/{staff_id}/reset-password",
                    json={"new_password": "ResetPass#789", "reason": "忘记密码"},
                )
                assert reset_resp.status_code == 200
                assert reset_resp.json()["must_change_password"] is True
                assert reset_resp.json()["auth_version"] == 3  # 1->2(自主改密)->3(重置)
                assert (await staff_client.get("/api/v1/auth/me")).status_code == 401

                # 使用重置密码重新登录后仍受强制改密门禁约束
                relogin = await _login(staff_client, email, "ResetPass#789")
                assert relogin["must_change_password"] is True

                # 7. 停用账号（不物理删除）-> 递增 auth_version -> 既有会话秒级 401
                deact_resp = await admin_client.post(
                    f"/api/v1/admin/staff/{staff_id}/status",
                    json={"is_active": False, "reason": "离职停用"},
                )
                assert deact_resp.status_code == 200
                assert deact_resp.json()["is_active"] is False
                assert deact_resp.json()["auth_version"] == 4
                assert (await staff_client.get("/api/v1/auth/me")).status_code == 401

                # 重新启用后可正常登录且历史账号仍完整存在
                act_resp = await admin_client.post(
                    f"/api/v1/admin/staff/{staff_id}/status",
                    json={"is_active": True, "reason": "返聘启用"},
                )
                assert act_resp.status_code == 200
                assert act_resp.json()["is_active"] is True
                relogin2 = await _login(staff_client, email, "ResetPass#789")
                assert relogin2["id"] == staff_id

        # 8. 核验全部审计记录均不含密码明文或哈希
        async with session_factory() as session:
            db_staff = await session.get(StaffAccount, staff_id)
            assert db_staff is not None
            stored_hash = db_staff.password_hash

            events = (
                await session.scalars(
                    select(AuditEventRecord)
                    .where(
                        AuditEventRecord.event_type == EVENT_SECURITY_PERMISSION_CHANGED,
                        AuditEventRecord.entity_type == "StaffAccount",
                        AuditEventRecord.entity_id == staff_id,
                    )
                    .order_by(AuditEventRecord.created_at.asc())
                )
            ).all()
            actions = [ev.payload["action"] for ev in events]
            assert actions == [
                "staff_created",
                "password_changed_by_self",
                "staff_updated",
                "staff_password_reset",
                "staff_deactivated",
                "staff_activated",
            ]
            serialized = json.dumps([ev.payload for ev in events], ensure_ascii=False)
            for secret in (
                "InitSecret#123",
                "StrongPass#456",
                "ResetPass#789",
                stored_hash,
                "pbkdf2_sha256$",
            ):
                assert secret not in serialized
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_last_active_system_admin_cannot_be_deactivated_or_demoted() -> None:
    from sqlalchemy import delete, update

    from wings.platform.workspace import StaffRoleRecord

    app, db_url = _make_app()
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)

    # 先确保当前隔离库中仅有 STAFF-ADMIN-001 一名活跃 SystemAdmin
    saved_admin_ids: list[str] = []
    try:
        async with session_factory() as session, session.begin():
            other_admin_ids = list(
                (
                    await session.scalars(
                        select(StaffRoleRecord.staff_id).where(
                            StaffRoleRecord.role_id == "ROLE-SYSTEM-ADMIN",
                            StaffRoleRecord.staff_id != "STAFF-ADMIN-001",
                        )
                    )
                ).all()
            )
            saved_admin_ids = other_admin_ids
            if other_admin_ids:
                await session.execute(
                    update(StaffAccount)
                    .where(StaffAccount.id.in_(other_admin_ids))
                    .values(is_active=False)
                )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as client:
            await _login(client, "admin@wings-hr.cn", "wings-admin-123")

            # 1. 最后 1 名活跃 SystemAdmin 自我停用 -> 422 拒绝
            self_deact = await client.post(
                "/api/v1/admin/staff/STAFF-ADMIN-001/status",
                json={"is_active": False, "reason": "误操作自我停用"},
            )
            assert self_deact.status_code == 422

            # 2. 最后 1 名活跃 SystemAdmin 自我解绑/降级 -> 422 拒绝
            self_demote = await client.patch(
                "/api/v1/admin/staff/STAFF-ADMIN-001",
                json={"role_codes": ["Operator"], "reason": "误操作自我降权"},
            )
            assert self_demote.status_code == 422

            # 3. 确认账号仍处于活跃且具备完整管理权限
            me_resp = await client.get("/api/v1/auth/me")
            assert me_resp.status_code == 200
            assert "SystemAdmin" in me_resp.json()["roles"]

            # 4. 若存在第 2 名活跃管理员，则允许停用其中 1 名，但之后剩最后 1 名仍禁止停用
            suffix = uuid.uuid4().hex[:8]
            second_resp = await client.post(
                "/api/v1/admin/staff",
                json={
                    "email": f"admin2-{suffix}@wings-hr.cn",
                    "display_name": "备份管理员",
                    "initial_password": "BackupAdmin#123",
                    "role_codes": ["SystemAdmin"],
                    "data_scope": {"is_all": True, "client_ids": [], "site_ids": []},
                },
            )
            assert second_resp.status_code == 201
            second_id = second_resp.json()["id"]

            deact_second = await client.post(
                f"/api/v1/admin/staff/{second_id}/status",
                json={"is_active": False, "reason": "临时停用备份管理员"},
            )
            assert deact_second.status_code == 200

            # 再次尝试停用最后 1 名 -> 仍被拒绝
            still_blocked = await client.post(
                "/api/v1/admin/staff/STAFF-ADMIN-001/status",
                json={"is_active": False},
            )
            assert still_blocked.status_code == 422

            # 清理临时创建的第 2 管理员账号
            async with session_factory() as session, session.begin():
                await session.execute(
                    delete(StaffAccount).where(StaffAccount.id == second_id)
                )
    finally:
        if saved_admin_ids:
            async with session_factory() as session, session.begin():
                await session.execute(
                    update(StaffAccount)
                    .where(StaffAccount.id.in_(saved_admin_ids))
                    .values(is_active=True)
                )
        await engine.dispose()


@pytest.mark.asyncio
async def test_data_scope_tree_grant_effective_access_and_audit_console() -> None:
    from datetime import timedelta

    from wings.delivery_and_audit import (
        EVENT_SECURITY_PERMISSION_CHANGED,
        SecurityAuditService,
    )
    from wings.shared import ActorType, DataScope

    app, db_url = _make_app()
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    client_a = f"CL-DSA-{suffix}"
    site_a1 = f"SITE-DSA1-{suffix}"
    site_a2_future = f"SITE-DSA2-{suffix}"
    client_b = f"CL-DSB-{suffix}"
    site_b1 = f"SITE-DSB1-{suffix}"
    staff_email = f"scoped-{suffix}@wings-hr.cn"
    now = datetime.now(tz=UTC)

    try:
        async with session_factory() as session, session.begin():
            session.add_all(
                [
                    Client(
                        id=client_a,
                        client_code=f"DSA-{suffix}",
                        name=f"华东企业-{suffix}",
                        industry="retail",
                        city_code="310100",
                        city_name="上海市",
                        legal_entity_name=f"华东法体-{suffix}",
                        tax_id=f"91310000{suffix[:8]}",
                        service_agreement_no=f"AGR-A-{suffix}",
                        contract_status="active",
                        settlement_cycle="weekly",
                        risk_tier="low",
                        historical_violation_count=0,
                        compliance_notes="",
                        created_at=now,
                        updated_at=now,
                    ),
                    Client(
                        id=client_b,
                        client_code=f"DSB-{suffix}",
                        name=f"华北企业-{suffix}",
                        industry="logistics",
                        city_code="110100",
                        city_name="北京市",
                        legal_entity_name=f"华北法体-{suffix}",
                        tax_id=f"91110000{suffix[:8]}",
                        service_agreement_no=f"AGR-B-{suffix}",
                        contract_status="active",
                        settlement_cycle="weekly",
                        risk_tier="low",
                        historical_violation_count=0,
                        compliance_notes="",
                        created_at=now,
                        updated_at=now,
                    ),
                ]
            )
            await session.flush()
            session.add_all(
                [
                    Site(
                        id=site_a1,
                        site_code=f"SA1-{suffix}",
                        client_id=client_a,
                        name=f"上海一店-{suffix}",
                        city_code="310100",
                        city_name="上海市",
                        district="徐汇区",
                        hourly_rate_cny=26,
                        overtime_multiplier=1.5,
                        status="active",
                        created_at=now,
                    ),
                    Site(
                        id=site_b1,
                        site_code=f"SB1-{suffix}",
                        client_id=client_b,
                        name=f"北京一仓-{suffix}",
                        city_code="110100",
                        city_name="北京市",
                        district="通州区",
                        hourly_rate_cny=27,
                        overtime_multiplier=1.5,
                        status="active",
                        created_at=now,
                    ),
                ]
            )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as admin_client:
            await _login(admin_client, "admin@wings-hr.cn", "wings-admin-123")

            # 创建测试运营专员
            created_resp = await admin_client.post(
                "/api/v1/admin/staff",
                json={
                    "email": staff_email,
                    "display_name": "区域专员",
                    "initial_password": "ScopeInit#123",
                    "role_codes": ["Operator"],
                    "data_scope": {"is_all": True, "client_ids": [], "site_ids": []},
                },
            )
            assert created_resp.status_code == 201
            staff_id = created_resp.json()["id"]

            # 1. 非法企业/站点 ID 被拒绝（422）
            bad_scope = await admin_client.put(
                f"/api/v1/admin/staff/{staff_id}/data-scope",
                json={
                    "is_all": False,
                    "client_ids": ["CL-NOT-EXIST"],
                    "site_ids": ["SITE-NOT-EXIST"],
                },
            )
            assert bad_scope.status_code == 422

            # 2. 更新为「华东企业 + 北京一仓」混合数据域
            update_scope = await admin_client.put(
                f"/api/v1/admin/staff/{staff_id}/data-scope",
                json={
                    "is_all": False,
                    "client_ids": [client_a],
                    "site_ids": [site_b1],
                    "reason": "划拨华东企业与北京一仓",
                },
            )
            assert update_scope.status_code == 200
            assert update_scope.json()["data_scope"] == {
                "is_all": False,
                "client_ids": [client_a],
                "site_ids": [site_b1],
            }

            # 3. 华东企业下新增未来站点 -> 生效权限总览动态覆盖该新增站点
            async with session_factory() as session, session.begin():
                session.add(
                    Site(
                        id=site_a2_future,
                        site_code=f"SA2-{suffix}",
                        client_id=client_a,
                        name=f"上海新开二店-{suffix}",
                        city_code="310100",
                        city_name="上海市",
                        district="静安区",
                        hourly_rate_cny=26,
                        overtime_multiplier=1.5,
                        status="active",
                        created_at=now,
                    )
                )

            eff_resp = await admin_client.get(
                f"/api/v1/admin/staff/{staff_id}/effective-access"
            )
            assert eff_resp.status_code == 200
            eff = eff_resp.json()
            assert eff["staff_id"] == staff_id
            assert sorted(r["code"] for r in eff["roles"]) == [
                "Operator",
            ]
            assert PermissionCode.APPROVAL_TICKET_STANDARD.value in eff["effective_permissions"]
            assert PermissionCode.APPROVAL_RISK_HIGH.value in eff["effective_permissions"]
            assert eff["data_scope"] == {
                "is_all": False,
                "client_ids": [client_a],
                "site_ids": [site_b1],
            }
            covered_site_ids = {s["id"] for s in eff["effective_sites"]}
            assert covered_site_ids == {site_a1, site_a2_future, site_b1}

            # 4. 员工自主改密登录后，管理员收回数据域 -> 员工下次请求立即生效
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
            ) as staff_client:
                await _login(staff_client, staff_email, "ScopeInit#123")
                assert (
                    await staff_client.post(
                        "/api/v1/auth/change-password",
                        json={
                            "current_password": "ScopeInit#123",
                            "new_password": "ScopeNew#456",
                        },
                    )
                ).status_code == 200

                shrink_resp = await admin_client.put(
                    f"/api/v1/admin/staff/{staff_id}/data-scope",
                    json={
                        "is_all": False,
                        "client_ids": [],
                        "site_ids": [site_b1],
                        "reason": "收回华东企业权限",
                    },
                )
                assert shrink_resp.status_code == 200

                me_after_shrink = await staff_client.get("/api/v1/auth/me")
                assert me_after_shrink.status_code == 200
                assert me_after_shrink.json()["data_scope"] == {
                    "is_all": False,
                    "client_ids": [],
                    "site_ids": [site_b1],
                }

            # 5. 安全审计台覆盖 4 类高敏事件、操作者、目标实体与时间范围筛选
            sec_audit = SecurityAuditService()
            t_old = now - timedelta(days=2)
            async with session_factory() as session, session.begin():
                await sec_audit.record_bulk_data_query(
                    session,
                    actor_staff_id="STAFF-CS-001",
                    actor_role="Operator",
                    tool_name="get_settlement_batch_summary",
                    query_criteria={"batch_code": f"BATCH-{suffix}", "phone": "13800001234"},
                    data_scope_summary=DataScope.restricted(
                        client_ids=[client_a]
                    ).to_summary_dict(),
                    result_count=15,
                    entity_type="BulkQuery",
                    entity_id=f"BQ-{suffix}",
                    created_at=now,
                )
                await sec_audit.record_attachment_original_view(
                    session,
                    actor_staff_id="STAFF-CR-001",
                    actor_role="Operator",
                    attachment_id=f"ATT-{suffix}",
                    entity_type="Ticket",
                    entity_id=f"TKT-{suffix}",
                    purpose="合规核查原件",
                    created_at=t_old,
                )
                await sec_audit.record_access_denied(
                    session,
                    actor_staff_id=staff_id,
                    actor_role="Operator",
                    resource_type="WorkThread",
                    resource_id=f"WT-{suffix}",
                    reason="跨企业越权访问",
                    required_permission=PermissionCode.WORKSPACE_USE.value,
                    created_at=now,
                )

            # 不同主体类型允许使用相同 ID，检索时以完整主体归因区分。
            shared_actor_id = f"ACTOR-{suffix}"
            audit_target_id = f"ACTOR-AUDIT-{suffix}"
            async with session_factory() as session, session.begin():
                for actor_type in ActorType:
                    await sec_audit.record_access_denied(
                        session,
                        actor_type=actor_type,
                        actor_id=shared_actor_id,
                        actor_role=None,
                        resource_type="WorkThread",
                        resource_id=audit_target_id,
                        reason="未持有目标会话权限",
                    )

            for actor_type in ActorType:
                result = await admin_client.get(
                    "/api/v1/admin/audit-events",
                    params={
                        "target_id": audit_target_id,
                        "actor_type": actor_type.value,
                        "actor_id": shared_actor_id,
                    },
                )
                assert result.status_code == 200
                assert result.json()["total"] == 1
                item = result.json()["items"][0]
                assert (item["actor_type"], item["actor_id"]) == (actor_type.value, shared_actor_id)

            # 按 permission_change + target_id 筛选并检查字段级 Diff
            perm_audit = await admin_client.get(
                "/api/v1/admin/audit-events",
                params={
                    "category": "permission_change",
                    "actor_staff_id": "STAFF-ADMIN-001",
                    "target_type": "StaffAccount",
                    "target_id": staff_id,
                },
            )
            assert perm_audit.status_code == 200
            perm_items = perm_audit.json()["items"]
            assert len(perm_items) >= 3
            attributed = await admin_client.get(
                "/api/v1/admin/audit-events",
                params={
                    "actor_type": "internal_staff",
                    "actor_id": "STAFF-ADMIN-001",
                    "target_id": staff_id,
                    "category": "permission_change",
                },
            )
            assert attributed.status_code == 200
            attributed_items = attributed.json()["items"]
            assert [item["id"] for item in attributed_items] == [item["id"] for item in perm_items]
            assert all(
                item["actor_type"] == "internal_staff" and item["actor_id"] == "STAFF-ADMIN-001"
                for item in attributed_items
            )
            assert all(
                item["event_type"] == EVENT_SECURITY_PERMISSION_CHANGED for item in perm_items
            )
            scope_change_items = [
                item
                for item in perm_items
                if item["payload"].get("action") == "staff_data_scope_updated"
            ]
            assert len(scope_change_items) == 2
            # 最新一次为收回华东企业
            latest_diff = scope_change_items[0]["field_diff"]
            assert latest_diff["client_ids"] == {"before": [client_a], "after": []}

            # 按 bulk_data_query 筛选并确认 PII 脱敏
            bulk_audit = await admin_client.get(
                "/api/v1/admin/audit-events",
                params={
                    "category": "bulk_data_query",
                    "target_id": f"BQ-{suffix}",
                },
            )
            assert bulk_audit.status_code == 200
            assert bulk_audit.json()["total"] == 1
            assert "13800001234" not in str(bulk_audit.json()["items"][0]["payload"])

            # 按时间范围过滤 attachment_original_view
            att_audit_recent = await admin_client.get(
                "/api/v1/admin/audit-events",
                params={
                    "category": "attachment_original_view",
                    "target_id": f"TKT-{suffix}",
                    "since": (now - timedelta(hours=1)).isoformat(),
                },
            )
            assert att_audit_recent.status_code == 200
            assert att_audit_recent.json()["total"] == 0

            att_audit_all = await admin_client.get(
                "/api/v1/admin/audit-events",
                params={
                    "category": "attachment_original_view",
                    "target_id": f"TKT-{suffix}",
                    "since": (now - timedelta(days=3)).isoformat(),
                    "until": (now - timedelta(days=1)).isoformat(),
                },
            )
            assert att_audit_all.status_code == 200
            assert att_audit_all.json()["total"] == 1

            # 按 access_denied 筛选
            denied_audit = await admin_client.get(
                "/api/v1/admin/audit-events",
                params={
                    "category": "access_denied",
                    "actor_staff_id": staff_id,
                    "target_id": f"WT-{suffix}",
                },
            )
            assert denied_audit.status_code == 200
            assert denied_audit.json()["total"] == 1
            assert denied_audit.json()["items"][0]["security_category"] == "access_denied"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_concurrent_deactivate_last_two_system_admins_prevents_lockout() -> None:
    import asyncio

    from sqlalchemy import delete, update

    from wings.platform.workspace import StaffRoleRecord

    app, db_url = _make_app()
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:8]
    saved_admin_ids: list[str] = []
    second_id = ""

    try:
        async with session_factory() as session, session.begin():
            other_admin_ids = list(
                (
                    await session.scalars(
                        select(StaffRoleRecord.staff_id).where(
                            StaffRoleRecord.role_id == "ROLE-SYSTEM-ADMIN",
                            StaffRoleRecord.staff_id != "STAFF-ADMIN-001",
                        )
                    )
                ).all()
            )
            saved_admin_ids = other_admin_ids
            if other_admin_ids:
                await session.execute(
                    update(StaffAccount)
                    .where(StaffAccount.id.in_(other_admin_ids))
                    .values(is_active=False)
                )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as c1, httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as c2:
            await _login(c1, "admin@wings-hr.cn", "wings-admin-123")
            create_resp = await c1.post(
                "/api/v1/admin/staff",
                json={
                    "email": f"peer-admin-{suffix}@wings-hr.cn",
                    "display_name": "并发备份管理员",
                    "initial_password": "PeerAdmin#123",
                    "role_codes": ["SystemAdmin"],
                    "data_scope": {"is_all": True, "client_ids": [], "site_ids": []},
                },
            )
            assert create_resp.status_code == 201
            second_id = create_resp.json()["id"]

            # 备份管理员先完成首登改密，再并发相互停用
            await _login(c2, f"peer-admin-{suffix}@wings-hr.cn", "PeerAdmin#123")
            assert (
                await c2.post(
                    "/api/v1/auth/change-password",
                    json={
                        "current_password": "PeerAdmin#123",
                        "new_password": "PeerAdmin#456",
                    },
                )
            ).status_code == 200

            r1, r2 = await asyncio.gather(
                c1.post(
                    f"/api/v1/admin/staff/{second_id}/status",
                    json={"is_active": False, "reason": "并发停用A"},
                ),
                c2.post(
                    "/api/v1/admin/staff/STAFF-ADMIN-001/status",
                    json={"is_active": False, "reason": "并发停用B"},
                ),
            )
            codes = sorted([r1.status_code, r2.status_code])
            assert codes == [200, 422], f"Expected [200, 422], got {codes}: {r1.text} | {r2.text}"

        # 确认至少仍有 1 名活跃 SystemAdmin，并恢复初始管理员状态
        async with session_factory() as session, session.begin():
            active_admins = list(
                (
                    await session.scalars(
                        select(StaffAccount.id)
                        .join(StaffRoleRecord, StaffRoleRecord.staff_id == StaffAccount.id)
                        .where(
                            StaffRoleRecord.role_id == "ROLE-SYSTEM-ADMIN",
                            StaffAccount.is_active.is_(True),
                        )
                    )
                ).all()
            )
            assert len(active_admins) == 1
            await session.execute(
                update(StaffAccount)
                .where(StaffAccount.id == "STAFF-ADMIN-001")
                .values(is_active=True)
            )
            if second_id:
                await session.execute(delete(StaffAccount).where(StaffAccount.id == second_id))
            if saved_admin_ids:
                await session.execute(
                    update(StaffAccount)
                    .where(StaffAccount.id.in_(saved_admin_ids))
                    .values(is_active=True)
                )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_64_char_role_code_assigned_and_audited_without_truncation() -> None:
    """64 字符自定义角色编码可分配给员工并完整落盘至 staff_accounts 与 audit_events。"""
    from sqlalchemy import delete

    app, db_url = _make_app()
    engine = create_async_engine(db_url, poolclass=NullPool)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    suffix = uuid.uuid4().hex[:6]
    long_code = f"custom_role_{suffix}_" + ("x" * (64 - len(f"custom_role_{suffix}_")))
    assert len(long_code) == 64
    email = f"longrole-{suffix}@wings-hr.cn"
    created_role_id: str | None = None
    created_staff_id: str | None = None

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as admin_client:
            await _login(admin_client, "admin@wings-hr.cn", "wings-admin-123")
            role_resp = await admin_client.post(
                "/api/v1/admin/roles",
                json={
                    "code": long_code,
                    "name": "超长编码角色",
                    "description": "验证 64 字符角色编码落盘",
                    "permission_codes": ["workspace:use"],
                },
            )
            assert role_resp.status_code == 201, role_resp.text
            created_role_id = role_resp.json()["id"]

            staff_resp = await admin_client.post(
                "/api/v1/admin/staff",
                json={
                    "email": email,
                    "display_name": "长角色员工",
                    "initial_password": "LongRole#123",
                    "role_codes": [long_code],
                    "data_scope": {"is_all": True, "client_ids": [], "site_ids": []},
                },
            )
            assert staff_resp.status_code == 201, staff_resp.text
            created_staff_id = staff_resp.json()["id"]
            assert staff_resp.json()["primary_role"] == long_code

        # 用新员工自主改密触发以其 64 字符主角色作为 actor_role 的审计落盘
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"  # type: ignore[arg-type]
        ) as staff_client:
            await _login(staff_client, email, "LongRole#123")
            pwd_resp = await staff_client.post(
                "/api/v1/auth/change-password",
                json={"current_password": "LongRole#123", "new_password": "LongRole#456"},
            )
            assert pwd_resp.status_code == 200, pwd_resp.text

        async with session_factory() as session:
            db_staff = await session.get(StaffAccount, created_staff_id)
            assert db_staff is not None
            assert db_staff.role == long_code
            ev = await session.scalar(
                select(AuditEventRecord)
                .where(
                    AuditEventRecord.entity_type == "StaffAccount",
                    AuditEventRecord.entity_id == created_staff_id,
                    AuditEventRecord.actor_role == long_code,
                )
                .limit(1)
            )
            assert ev is not None
            assert ev.actor_role == long_code
    finally:
        from wings.platform.workspace import RoleRecord

        async with session_factory() as session, session.begin():
            if created_staff_id:
                await session.execute(
                    delete(AuditEventRecord).where(
                        AuditEventRecord.entity_type == "StaffAccount",
                        AuditEventRecord.entity_id == created_staff_id,
                    )
                )
                await session.execute(
                    delete(StaffAccount).where(StaffAccount.id == created_staff_id)
                )
            if created_role_id:
                await session.execute(delete(RoleRecord).where(RoleRecord.id == created_role_id))
        await engine.dispose()



