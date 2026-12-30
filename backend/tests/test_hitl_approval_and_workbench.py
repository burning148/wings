"""基于真实 PostgreSQL 的 HITL 四类动作、角色门禁与工作台行为测试（Ticket #21 / T7）。

在真实 PostgreSQL（`wings_eval_t7` / `wings_eval`）上仅使用受控测试接缝
（FakeLLMProviderAdapter、InMemoryTelemetryExporter），零 SQLAlchemy 会话或仓储 Mock。
"""

from __future__ import annotations

import json
import os
import time
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    HighSignalCategory,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
    compute_edit_diff,
    compute_failure_mode_key,
)
from wings.domain_ledger import ShiftRecord, Ticket, reset_sandbox_ledger
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
)
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    EvidenceSourceType,
    OutboundOrigin,
    RiskLevel,
    TicketStatus,
)

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _get_eval_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL eval database not reachable: {exc}")


def test_alembic_0006_adds_hitl_and_high_signal_columns() -> None:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url)

    with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
        rev_row = conn.execute("SELECT version_num FROM public.alembic_version").fetchone()
        assert rev_row is not None
        assert rev_row[0] >= "20260401_0006"

        col_rows = conn.execute(
            """
            SELECT table_name, column_name
            FROM information_schema.columns
            WHERE table_schema = 'public'
              AND table_name IN ('approval_requests', 'audit_events', 'outbound_messages')
            """
        ).fetchall()
        columns_by_table: dict[str, set[str]] = {}
        for table_name, column_name in col_rows:
            columns_by_table.setdefault(table_name, set()).add(column_name)

        assert {
            "decided_by_role",
            "decided_at",
            "decision_note",
            "edited_disposition",
        }.issubset(columns_by_table["approval_requests"])
        assert {"actor_role", "high_signal_tag"}.issubset(columns_by_table["audit_events"])
        assert "amended_from_message_id" in columns_by_table["outbound_messages"]


def test_compute_edit_diff_distinguishes_minor_vs_substantial_edits() -> None:
    minor = compute_edit_diff(
        original_reply="经核对，您4月10日班次工时为8小时，实发金额为224元，目前已到账。",
        final_reply="经核对，您4月10日班次工时为8小时，实发金额为224元，目前已到账！",
        original_risk_level=RiskLevel.MEDIUM,
        final_risk_level=RiskLevel.MEDIUM,
    )
    assert minor.edit_ratio < 0.15
    assert minor.is_substantial_edit is False
    assert "proposed_reply" in minor.changed_fields
    assert minor.unified_diff

    substantial = compute_edit_diff(
        original_reply="您的扣款正在核实中，请耐心等待。",
        final_reply="经核查，您4月11日2小时加班费漏算且100元工服押金扣款违规，已发起补发与退还流程，将在2个工作日内到账。",
        original_risk_level=RiskLevel.MEDIUM,
        final_risk_level=RiskLevel.HIGH,
        original_reconcile_action={"action": "review"},
        final_reconcile_action={"action": "refund_unlawful_deduction", "amount_cny": 150},
    )
    assert substantial.edit_ratio >= 0.15
    assert substantial.is_substantial_edit is True
    assert set(substantial.changed_fields) >= {
        "proposed_reply",
        "risk_level",
        "reconcile_action",
    }
    assert substantial.field_diffs["risk_level"] == {"before": "medium", "after": "high"}

    mode_key = compute_failure_mode_key(
        category=HighSignalCategory.SUBSTANTIAL_EDIT_APPROVE,
        reason="risk_level_and_reply_edited",
        entity_type="Ticket",
    )
    assert mode_key == "ticket:substantial_edit_approve:risk_level_and_reply_edited"


def _make_test_app(
    *,
    db_url: str,
    fake_adapter: FakeLLMProviderAdapter | None = None,
    exporter: InMemoryTelemetryExporter | None = None,
) -> Any:
    adapter = fake_adapter or FakeLLMProviderAdapter(provider_name=ProviderName.DOUBAO_ARK)
    settings = AppSettings(
        app_env="local",
        database_url=db_url,
        config_dir=CONFIG_DIR,
        frontend_dist_dir=None,
        use_fake_provider=True,
    )
    return create_app(
        settings,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
        telemetry_exporter=exporter or InMemoryTelemetryExporter(),
    )


async def _login_staff(
    client: httpx.AsyncClient,
    *,
    account: str,
    password: str,
) -> None:
    """通过真实员工登录接口建立测试会话。"""
    resp = await client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password},
    )
    assert resp.status_code == 200, resp.text


@pytest_asyncio.fixture
async def eval_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        yield db_url, factory
    finally:
        await engine.dispose()


async def _create_medium_risk_pending_ticket(
    client: httpx.AsyncClient,
    *,
    worker_code: str = "WK-SH-006",
) -> dict[str, Any]:
    """通过真实事件接口创建待处置专员（CaseSpecialist）审批的中风险服务工单。"""
    resp = await client.post(
        "/api/v1/events/ticket-messages",
        json={
            "event_id": f"evt-med-{uuid.uuid4().hex[:8]}",
            "worker_code": worker_code,
            "content": "1月2日我明明干了班次，怎么系统漏单查不到记录也没发工资？",
            "occurred_at": "2026-04-15T10:15:00Z",
            "execution": "sync",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == TicketStatus.PENDING_APPROVAL.value
    assert body["assigned_role"] == ActorRole.OPERATOR.value
    assert body["approval_request_id"] is not None
    return body


async def _create_high_risk_pending_ticket(
    client: httpx.AsyncClient,
    *,
    worker_code: str = "WK-SZ-002",
) -> dict[str, Any]:
    """通过真实事件接口创建待风控审核员（ComplianceReviewer）审批的高风险服务工单。"""
    resp = await client.post(
        "/api/v1/events/ticket-messages",
        json={
            "event_id": f"evt-high-{uuid.uuid4().hex[:8]}",
            "worker_code": worker_code,
            "site_code": "SZ-LONGHUA-02",
            "content": "我在龙华仓搬货砸伤了脚还在住院，欠薪没人管，明天打12333举报！",
            "occurred_at": "2026-04-15T10:05:00Z",
            "execution": "sync",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == TicketStatus.PENDING_APPROVAL.value
    assert body["risk_level"] == RiskLevel.HIGH.value
    assert body["assigned_role"] == ActorRole.OPERATOR.value
    assert body["approval_request_id"] is not None
    return body


def _medium_empty_shift_script() -> list[ScriptedResponse]:
    return [
        ScriptedResponse(
            tool_calls=[
                ToolCall(
                    id="tc_med_1",
                    name="get_worker_shift_attendance",
                    arguments={"date_from": "2026-01-01", "date_to": "2026-01-03"},
                )
            ],
            usage=TokenUsage(input_tokens=150, output_tokens=50),
        ),
        ScriptedResponse(
            content=json.dumps(
                {
                    "intent": "missing_shift_inquiry",
                    "risk_level": "medium",
                    "summary": "查询区间内无班次记录，需人工复核补录。",
                    "proposed_reply": "系统暂未查询到您1月2日的班次记录，已转人工专员进一步核对。",
                    "citations": [],
                    "reconcile_action": {
                        "action": "manual_shift_audit",
                        "shift_date": "2026-01-02",
                    },
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=200, output_tokens=70),
        ),
    ]


def _high_risk_script() -> list[ScriptedResponse]:
    return [
        ScriptedResponse(
            content=json.dumps(
                {
                    "intent": "high_risk_complaint",
                    "risk_level": "high",
                    "summary": "零工反馈工伤住院与12333举报威胁，须风控审核员优先介入。",
                    "proposed_reply": (
                        "我们高度重视您在站点受伤与结算情况，已安排风控专员优先跟进核查。"
                    ),
                    "citations": [
                        {
                            "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                            "record_id": "NAT-INJURY-001@v1.0",
                            "verified_facts": {"emergency_report_hours": 24},
                        }
                    ],
                    "reconcile_action": None,
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=200, output_tokens=80),
        )
    ]


async def test_admin_lacks_approval_permission_and_operator_can_approve(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*_medium_empty_shift_script(), *_high_risk_script()],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(
            client,
            account="lin.xiao@wings-hr.cn",
            password="wings-staff-123",
        )
        med = await _create_medium_risk_pending_ticket(client)
        high = await _create_high_risk_pending_ticket(client)
        invocations_before_hitl = len(fake.recorded_invocations)

        # 系统管理员没有业务审批权限。
        await client.post("/api/v1/auth/logout")
        await _login_staff(client, account="admin@wings-hr.cn", password="wings-admin-123")
        for action_payload in [
            {"action": "approve"},
            {"action": "edit_and_approve", "proposed_reply": "越权修改文本"},
            {"action": "reject_and_takeover", "decision_note": "越权接管"},
        ]:
            resp = await client.post(
                f"/api/v1/approvals/{high['approval_request_id']}/actions",
                json=action_payload,
            )
            assert resp.status_code == 403

        # 验证所有 403 拒绝后数据库零变更
        async with session_factory() as session:
            high_appr = (
                await session.execute(
                    select(ApprovalRequest).where(ApprovalRequest.id == high["approval_request_id"])
                )
            ).scalar_one()
            assert high_appr.status == ApprovalStatus.PENDING.value
            assert high_appr.assigned_role == ActorRole.OPERATOR.value
            assert high_appr.decided_by_role is None
            high_out_cnt = (
                await session.execute(
                    select(func.count())
                    .select_from(OutboundMessageRecord)
                    .where(OutboundMessageRecord.entity_id == high["ticket_id"])
                )
            ).scalar_one()
            assert high_out_cnt == 0

        # 运营专员可批准，审批不调用 LLM。
        await client.post("/api/v1/auth/logout")
        await _login_staff(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        t0 = time.monotonic()
        approve_resp = await client.post(
            f"/api/v1/approvals/{med['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={"action": "approve", "decision_note": "核对无误原样放行"},
        )
        elapsed_ms = (time.monotonic() - t0) * 1000
        assert approve_resp.status_code == 200
        assert elapsed_ms < 2000
        body = approve_resp.json()
        assert body["approval_status"] == ApprovalStatus.APPROVED.value
        assert body["entity_status"] == TicketStatus.RESOLVED.value
        assert body["outbound_origin"] == OutboundOrigin.AI_APPROVED.value
        assert body["outbound_ai_label"] == "【由 AI 智能助手生成】"
        assert body["outbound_content"].startswith("【由 AI 智能助手生成】")
        assert body["decided_by_role"] == ActorRole.OPERATOR.value
        assert len(fake.recorded_invocations) == invocations_before_hitl

        # 对已裁决的人工审批单重复批准 -> 409 Conflict
        dup_resp = await client.post(
            f"/api/v1/approvals/{med['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={"action": "approve"},
        )
        assert dup_resp.status_code == 409


async def test_edit_and_approve_persists_diff_label_redacts_pii_and_skips_llm(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=_medium_empty_shift_script(),
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(
            client,
            account="lin.xiao@wings-hr.cn",
            password="wings-staff-123",
        )
        med = await _create_medium_risk_pending_ticket(client, worker_code="WK-SH-001")
        invocations_before = len(fake.recorded_invocations)

        # 运营人员编辑 proposed_reply（误粘贴原始合成 PII）及对账动作
        edit_resp = await client.post(
            f"/api/v1/approvals/{med['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "action": "edit_and_approve",
                "proposed_reply": (
                    "您好林清河，我们已核实您1月2日静安门店排班缺漏情况，"
                    "请联系专员核对（勿拨打13800001001），补录将在2个工作日内完成并同步发放至尾号银行卡6222020000001001。"
                ),
                "risk_level": "medium",
                "reconcile_action": {
                    "action": "backfill_missing_shift",
                    "shift_date": "2026-01-02",
                    "approved_hours": 8,
                },
                "decision_note": "已补充明确补录时效并更新核对动作",
            },
        )
        assert edit_resp.status_code == 200
        body = edit_resp.json()
        assert len(fake.recorded_invocations) == invocations_before
        assert body["approval_status"] == ApprovalStatus.EDITED_APPROVED.value
        assert body["entity_status"] == TicketStatus.RESOLVED.value
        assert body["outbound_origin"] == OutboundOrigin.AI_EDITED_APPROVED.value
        assert body["outbound_ai_label"] == "【由 AI 辅助生成并经人工审核】"
        assert body["outbound_content"].startswith("【由 AI 辅助生成并经人工审核】")
        assert body["pii_redacted_in_outbound"] is True
        assert body["high_signal_tag"] == HighSignalCategory.SUBSTANTIAL_EDIT_APPROVE.value
        assert body["edit_diff"]["is_substantial_edit"] is True
        assert "proposed_reply" in body["edit_diff"]["changed_fields"]
        assert "reconcile_action" in body["edit_diff"]["changed_fields"]

        # 验证对外答复、审计事件与人工审批单中均无原始合成 PII
        for raw_pii in ("林清河", "13800001001", "6222020000001001"):
            assert raw_pii not in body["outbound_content"]
            assert raw_pii not in json.dumps(body["edit_diff"], ensure_ascii=False)

    async with session_factory() as session:
        # 原始 AI 拟议处置方案（DispositionPlan）保持不可变！
        plan = (
            await session.execute(
                select(DispositionPlan).where(DispositionPlan.id == med["disposition_plan_id"])
            )
        ).scalar_one()
        assert "系统暂未查询到您1月2日的班次记录" in plan.proposed_reply

        # 审计事件（AuditEvent）记录结构化差异与高信号标记
        audit = (
            await session.execute(
                select(AuditEventRecord).where(
                    AuditEventRecord.entity_id == med["ticket_id"],
                    AuditEventRecord.event_type == "approval_edited_approved",
                )
            )
        ).scalar_one()
        assert audit.high_signal_tag == HighSignalCategory.SUBSTANTIAL_EDIT_APPROVE.value
        assert audit.payload["edit_diff"]["is_substantial_edit"] is True
        assert "aht_seconds" in audit.payload

        ticket = (
            await session.execute(select(Ticket).where(Ticket.id == med["ticket_id"]))
        ).scalar_one()
        assert ticket.is_high_signal is True
        assert ticket.status == TicketStatus.RESOLVED.value


async def test_reject_and_takeover_plus_human_reply(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, _ = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=_high_risk_script(),
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(
            client,
            account="chen.mo@wings-hr.cn",
            password="wings-risk-123",
        )
        high = await _create_high_risk_pending_ticket(client)
        invocations_before = len(fake.recorded_invocations)

        # 1. 对高风险人工审批单执行驳回并人工接管
        rej_resp = await client.post(
            f"/api/v1/approvals/{high['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "action": "reject_and_takeover",
                "decision_note": "工伤案件需风控专员独立撰写正式函件",
            },
        )
        assert rej_resp.status_code == 200
        rej_body = rej_resp.json()
        assert rej_body["approval_status"] == ApprovalStatus.REJECTED_TAKEOVER.value
        assert rej_body["entity_status"] == TicketStatus.HUMAN_TAKEOVER.value
        assert rej_body["outbound_message_id"] is None
        assert rej_body["high_signal_tag"] == HighSignalCategory.REJECT_AND_TAKEOVER.value

        # 系统管理员没有人工接管回复权限。
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as cs_client:
            await _login_staff(
                cs_client,
                account="admin@wings-hr.cn",
                password="wings-admin-123",
            )
            bad_takeover = await cs_client.post(
                f"/api/v1/entities/Ticket/{high['ticket_id']}/takeover-reply",
                json={"content": "越权人工回复"},
            )
            assert bad_takeover.status_code == 403

        # 运营专员提交人工对外答复并触发 PII 脱敏校验
        reply_resp = await client.post(
            f"/api/v1/entities/Ticket/{high['ticket_id']}/takeover-reply",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "content": (
                    "风控专员已接管您的工伤理赔与工资核查，请勿泄露13800001008，24小时内回电。"
                ),
                "decision_note": "已电话建档并出具书面说明",
            },
        )
        assert reply_resp.status_code == 200
        reply_body = reply_resp.json()
        assert reply_body["entity_status"] == TicketStatus.RESOLVED.value
        assert reply_body["outbound_origin"] == OutboundOrigin.HUMAN_TAKEOVER.value
        assert reply_body["outbound_ai_label"] == "【由人工专员回复】"
        assert reply_body["outbound_content"].startswith("【由人工专员回复】")
        assert "13800001008" not in reply_body["outbound_content"]

        assert len(fake.recorded_invocations) == invocations_before


def _low_risk_auto_close_script() -> list[ScriptedResponse]:
    return [
        ScriptedResponse(
            tool_calls=[
                ToolCall(
                    id="tc_low_1",
                    name="get_worker_shift_attendance",
                    arguments={"date_from": "2026-04-10", "date_to": "2026-04-12"},
                ),
                ToolCall(
                    id="tc_low_2",
                    name="get_worker_payout_breakdown",
                    arguments={"date_from": "2026-04-08", "date_to": "2026-04-14"},
                ),
            ],
            usage=TokenUsage(input_tokens=200, output_tokens=60),
        ),
        ScriptedResponse(
            content=json.dumps(
                {
                    "intent": "attendance_payout_inquiry",
                    "risk_level": "low",
                    "summary": "核对3个正常班次共24小时，实发672元已到账。",
                    "proposed_reply": (
                        "经核对，您4月10日至12日共完成24小时正常班次，本期实发672元已到账。"
                    ),
                    "citations": [
                        {
                            "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                            "record_id": "SH-20260410-001",
                            "verified_facts": {
                                "approved_hours": 8.0,
                                "attendance_status": "normal",
                            },
                        },
                        {
                            "source_type": EvidenceSourceType.PAYOUT_ITEM.value,
                            "record_id": "PO-20260414-001",
                            "verified_facts": {"net_amount_cny": 672.0, "payout_status": "paid"},
                        },
                    ],
                    "reconcile_action": None,
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=300, output_tokens=90),
        ),
    ]


async def test_reopen_and_amend_is_strictly_append_only_with_role_gate_and_pii_redaction(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*_low_risk_auto_close_script(), *_high_risk_script()],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(
            client,
            account="lin.xiao@wings-hr.cn",
            password="wings-staff-123",
        )
        # 1. 创建一条自动闭环（resolved）的低风险服务工单
        low_resp = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-low-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "site_code": "SH-JINGAN-01",
                "content": "请帮我核对4月10日到12日工时和实发金额。",
                "occurred_at": "2026-04-15T10:00:00Z",
                "execution": "sync",
            },
        )
        assert low_resp.status_code == 200
        low = low_resp.json()
        assert low["status"] == TicketStatus.RESOLVED.value
        orig_outbound_id = low["outbound_message_id"]
        orig_outbound_content = low["outbound_content"]
        assert orig_outbound_id is not None

        # 2. 处置专员对自动闭环的服务工单执行重开并更正
        amend_resp = await client.post(
            f"/api/v1/entities/Ticket/{low['ticket_id']}/reopen-amend",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "reason": "事后复核发现4月12日存在夜班津贴漏计，需更正答复并人工跟进",
                "amended_reply": (
                    "更正说明：经人工复核，林清河您4月12日夜班津贴30元漏计（核对号13800001001），"
                    "将在下一周期补发，特此致歉并更正前次答复。"
                ),
            },
        )
        assert amend_resp.status_code == 200
        amend = amend_resp.json()
        assert amend["entity_status"] == TicketStatus.HUMAN_TAKEOVER.value
        assert amend["outbound_origin"] == OutboundOrigin.HUMAN_AMEND.value
        assert amend["outbound_ai_label"] == "【由人工专员回复】"
        assert amend["outbound_content"].startswith("【由人工专员回复】")
        assert amend["amended_from_message_id"] == orig_outbound_id
        assert amend["high_signal_tag"] == HighSignalCategory.REOPEN_AND_AMEND.value
        assert amend["pii_redacted_in_outbound"] is True
        assert "林清河" not in amend["outbound_content"]
        assert "13800001001" not in amend["outbound_content"]

        # 3. 仍处于 pending_approval 的高风险服务工单不可重开更正 -> 409
        high = await _create_high_risk_pending_ticket(client)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as cr_client:
            await _login_staff(
                cr_client,
                account="chen.mo@wings-hr.cn",
                password="wings-risk-123",
            )
            bad_pending = await cr_client.post(
                f"/api/v1/entities/Ticket/{high['ticket_id']}/reopen-amend",
                json={"reason": "误操作", "amended_reply": "尚未结案不能重开"},
            )
            assert bad_pending.status_code == 409

            # 先批准该高风险服务工单使其变为 resolved
            ok_appr = await cr_client.post(
                f"/api/v1/approvals/{high['approval_request_id']}/actions",
                json={"action": "approve"},
            )
            assert ok_appr.status_code == 200

            # 风控审核员有权对高风险已结案服务工单重开更正 -> 200
            ok_reopen_high = await cr_client.post(
                f"/api/v1/entities/Ticket/{high['ticket_id']}/reopen-amend",
                json={
                    "reason": "风控补充工伤报备指引",
                    "amended_reply": "风控更正补充：请保留就诊票据。",
                },
            )
            assert ok_reopen_high.status_code == 200
            assert ok_reopen_high.json()["entity_status"] == TicketStatus.HUMAN_TAKEOVER.value

    # 验证严格 Append-Only：原始对外答复与审计事件记录完全未被修改！
    async with session_factory() as session:
        outs = (
            (
                await session.execute(
                    select(OutboundMessageRecord)
                    .where(OutboundMessageRecord.entity_id == low["ticket_id"])
                    .order_by(OutboundMessageRecord.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(outs) == 2
        assert outs[0].id == orig_outbound_id
        assert outs[0].content == orig_outbound_content
        assert outs[0].origin == OutboundOrigin.AI_AUTO.value
        assert outs[1].origin == OutboundOrigin.HUMAN_AMEND.value
        assert outs[1].amended_from_message_id == orig_outbound_id

        audits = (
            (
                await session.execute(
                    select(AuditEventRecord)
                    .where(AuditEventRecord.entity_id == low["ticket_id"])
                    .order_by(AuditEventRecord.created_at.asc())
                )
            )
            .scalars()
            .all()
        )
        assert [a.event_type for a in audits] == ["auto_resolved", "reopen_and_amend"]
        assert audits[1].high_signal_tag == HighSignalCategory.REOPEN_AND_AMEND.value


async def test_minor_edit_and_approve_not_high_signal_and_one_step_takeover_and_validation(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*_medium_empty_shift_script(), *_medium_empty_shift_script()],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(
            client,
            account="lin.xiao@wings-hr.cn",
            password="wings-staff-123",
        )
        med1 = await _create_medium_risk_pending_ticket(client, worker_code="WK-SH-006")
        med2 = await _create_medium_risk_pending_ticket(client, worker_code="WK-SH-001")
        invocations_before = len(fake.recorded_invocations)

        # edit_and_approve 提交空白 proposed_reply -> 422
        blank_edit = await client.post(
            f"/api/v1/approvals/{med1['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={"action": "edit_and_approve", "proposed_reply": "   "},
        )
        assert blank_edit.status_code == 422

        # 仅轻微标点微调 -> 使用 AI_EDITED_APPROVED 标识，不标记高信号
        minor_resp = await client.post(
            f"/api/v1/approvals/{med1['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "action": "edit_and_approve",
                "proposed_reply": "系统暂未查询到您1月2日的班次记录，已转人工专员进一步核对！",
            },
        )
        assert minor_resp.status_code == 200
        minor = minor_resp.json()
        assert minor["outbound_ai_label"] == "【由 AI 辅助生成并经人工审核】"
        assert minor["edit_diff"]["is_substantial_edit"] is False
        assert minor["high_signal_tag"] is None

        # 携带 finalize_takeover=True 的一步式驳回接管立即结案
        one_step = await client.post(
            f"/api/v1/approvals/{med2['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "action": "reject_and_takeover",
                "finalize_takeover": True,
                "proposed_reply": "您好林清河，专员已直接核实并安排人工补录（勿拨13800001001）。",
                "decision_note": "一键人工接管并回复结案",
            },
        )
        assert one_step.status_code == 200
        one_body = one_step.json()
        assert one_body["approval_status"] == ApprovalStatus.REJECTED_TAKEOVER.value
        assert one_body["entity_status"] == TicketStatus.RESOLVED.value
        assert one_body["outbound_origin"] == OutboundOrigin.HUMAN_TAKEOVER.value
        assert one_body["outbound_ai_label"] == "【由人工专员回复】"
        assert one_body["high_signal_tag"] == HighSignalCategory.REJECT_AND_TAKEOVER.value
        assert one_body["pii_redacted_in_outbound"] is True
        assert "林清河" not in one_body["outbound_content"]
        assert "13800001001" not in one_body["outbound_content"]

        # 携带 finalize_after_amend=True 的重开更正直达 resolved
        fin_amend = await client.post(
            f"/api/v1/entities/Ticket/{med2['ticket_id']}/reopen-amend",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "reason": "补充说明补录完成时效",
                "amended_reply": "更正补充：补录将于明日18:00前完成。",
                "finalize_after_amend": True,
            },
        )
        assert fin_amend.status_code == 200
        fin_body = fin_amend.json()
        assert fin_body["entity_status"] == TicketStatus.RESOLVED.value
        assert fin_body["outbound_origin"] == OutboundOrigin.HUMAN_AMEND.value
        assert fin_body["amended_from_message_id"] == one_body["outbound_message_id"]
        assert len(fake.recorded_invocations) == invocations_before

    async with session_factory() as session:
        t1_row = (
            await session.execute(select(Ticket).where(Ticket.id == med1["ticket_id"]))
        ).scalar_one()
        assert t1_row.is_high_signal is False


async def test_edit_and_approve_rejects_risk_downgrade(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*_high_risk_script(), *_medium_empty_shift_script()],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(
            client,
            account="chen.mo@wings-hr.cn",
            password="wings-risk-123",
        )
        high = await _create_high_risk_pending_ticket(client)
        med = await _create_medium_risk_pending_ticket(client)

        async with session_factory() as session:
            high_audits_before = (
                await session.execute(
                    select(func.count())
                    .select_from(AuditEventRecord)
                    .where(AuditEventRecord.entity_id == high["ticket_id"])
                )
            ).scalar_one()
            med_audits_before = (
                await session.execute(
                    select(func.count())
                    .select_from(AuditEventRecord)
                    .where(AuditEventRecord.entity_id == med["ticket_id"])
                )
            ).scalar_one()

        # 1. 风控审核员尝试将高风险降级为中风险或低风险 => 422
        for downgraded in ("medium", "low"):
            resp = await client.post(
                f"/api/v1/approvals/{high['approval_request_id']}/actions",
                headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
                json={
                    "action": "edit_and_approve",
                    "proposed_reply": "尝试调低风险等级后放行。",
                    "risk_level": downgraded,
                },
            )
            assert resp.status_code == 422

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as cs_client:
            await _login_staff(
                cs_client,
                account="lin.xiao@wings-hr.cn",
                password="wings-staff-123",
            )
            # 2. 处置专员尝试将中风险降级为低风险 => 422
            resp_med_down = await cs_client.post(
                f"/api/v1/approvals/{med['approval_request_id']}/actions",
                json={
                    "action": "edit_and_approve",
                    "proposed_reply": "尝试将中风险降为低风险。",
                    "risk_level": "low",
                },
            )
            assert resp_med_down.status_code == 422

    # 验证两条审批单与处置事项均无任何数据库变更
    async with session_factory() as session:
        high_appr = (
            await session.execute(
                select(ApprovalRequest).where(ApprovalRequest.id == high["approval_request_id"])
            )
        ).scalar_one()
        assert high_appr.status == ApprovalStatus.PENDING.value
        assert high_appr.risk_level == RiskLevel.HIGH.value
        assert high_appr.decided_by_role is None

        med_appr = (
            await session.execute(
                select(ApprovalRequest).where(ApprovalRequest.id == med["approval_request_id"])
            )
        ).scalar_one()
        assert med_appr.status == ApprovalStatus.PENDING.value
        assert med_appr.risk_level == RiskLevel.MEDIUM.value
        assert med_appr.decided_by_role is None

        for entity_id, expected_audits in (
            (high["ticket_id"], high_audits_before),
            (med["ticket_id"], med_audits_before),
        ):
            out_cnt = (
                await session.execute(
                    select(func.count())
                    .select_from(OutboundMessageRecord)
                    .where(OutboundMessageRecord.entity_id == entity_id)
                )
            ).scalar_one()
            assert out_cnt == 0
            aud_cnt = (
                await session.execute(
                    select(func.count())
                    .select_from(AuditEventRecord)
                    .where(AuditEventRecord.entity_id == entity_id)
                )
            ).scalar_one()
            assert aud_cnt == expected_audits


async def test_compliance_review_manual_actions_redact_client_worker_known_names(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db

    def _cr_high_script() -> ScriptedResponse:
        return ScriptedResponse(
            content=json.dumps(
                {
                    "verdict": "block",
                    "risk_level": "high",
                    "summary": "岗位文本包含性别限制与工服押金红线，须拦截整改。",
                    "proposed_reply": "请删除性别限制与工服押金条款后重新提交。",
                    "violations": [
                        {
                            "excerpt": "仅限男性，需交200元工服押金",
                            "rule_ref": "NAT-DISC-001@v1.0",
                            "severity": "high",
                            "reason": "违反就业促进法性别歧视红线",
                            "rewrite_suggestion": "改为年满18周岁均可报名，免费领用工服。",
                        }
                    ],
                    "citations": [
                        {
                            "source_type": EvidenceSourceType.COMPLIANCE_RULE.value,
                            "record_id": "NAT-DISC-001@v1.0",
                            "verified_facts": {"rule_ref": "NAT-DISC-001@v1.0"},
                        }
                    ],
                    "previous_violation_checks": [],
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=240, output_tokens=90),
        )

    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[_cr_high_script(), _cr_high_script()],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(
            client,
            account="chen.mo@wings-hr.cn",
            password="wings-risk-123",
        )
        # 在 Client-SH 下创建两条合规预审单（其预置零工 WK-SH-001 为林清河）
        r1 = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": f"evt-cr-pii-1-{uuid.uuid4().hex[:8]}",
                "client_code": "Client-SH",
                "site_code": "SH-JINGAN-01",
                "review_type": "job_posting",
                "target_text": "静安门店招兼职，仅限男性，需交200元工服押金。",
                "occurred_at": "2026-04-15T10:10:00Z",
                "execution": "sync",
            },
        )
        assert r1.status_code == 200
        cr1 = r1.json()
        assert cr1["approval_request_id"] is not None

        r2 = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": f"evt-cr-pii-2-{uuid.uuid4().hex[:8]}",
                "client_code": "Client-SH",
                "site_code": "SH-JINGAN-01",
                "review_type": "job_posting",
                "target_text": "静安门店招兼职，仅限男性，需交200元工服押金。",
                "occurred_at": "2026-04-15T10:11:00Z",
                "execution": "sync",
            },
        )
        assert r2.status_code == 200
        cr2 = r2.json()
        assert cr2["approval_request_id"] is not None

        # 1. 改后放行包含已知零工姓名“林清河”
        edit_resp = await client.post(
            f"/api/v1/approvals/{cr1['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "action": "edit_and_approve",
                "proposed_reply": (
                    "经核查零工林清河反馈的岗位文本含歧视与押金条款，请按合规建议整改。"
                ),
                "decision_note": "核对林清河反馈记录后修改放行",
                "verdict": "block",
            },
        )
        assert edit_resp.status_code == 200
        edit_body = edit_resp.json()
        assert edit_body["pii_redacted_in_outbound"] is True
        assert "林清河" not in edit_body["outbound_content"]

        # 2. 在 cr1 上重开并更正包含已知零工姓名“林清河”
        amend_resp = await client.post(
            f"/api/v1/entities/ComplianceReview/{cr1['review_id']}/reopen-amend",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "reason": "补充核对林清河所属站点整改说明",
                "amended_reply": "更正说明：经复核林清河反馈事项，请同步下架门店纸质海报。",
                "finalize_after_amend": True,
            },
        )
        assert amend_resp.status_code == 200
        amend_body = amend_resp.json()
        assert amend_body["pii_redacted_in_outbound"] is True
        assert "林清河" not in amend_body["outbound_content"]

        # 3. 在 cr2 上驳回接管（含即时人工回复）并包含“林清河”
        takeover_resp = await client.post(
            f"/api/v1/approvals/{cr2['approval_request_id']}/actions",
            headers={"X-Wings-Actor-Role": ActorRole.OPERATOR.value},
            json={
                "action": "reject_and_takeover",
                "finalize_takeover": True,
                "proposed_reply": (
                    "风控人工接管通知：请勿在岗位说明中点名零工林清河并删除押金要求。"
                ),
                "decision_note": "涉及林清河投诉，人工接管回复",
                "verdict": "block",
            },
        )
        assert takeover_resp.status_code == 200
        takeover_body = takeover_resp.json()
        assert takeover_body["pii_redacted_in_outbound"] is True
        assert "林清河" not in takeover_body["outbound_content"]

    # 验证两条预审单持久化的对外答复与审计事件中均无原始“林清河”
    async with session_factory() as session:
        for rid in (cr1["review_id"], cr2["review_id"]):
            outs = (
                (
                    await session.execute(
                        select(OutboundMessageRecord).where(
                            OutboundMessageRecord.entity_type == "ComplianceReview",
                            OutboundMessageRecord.entity_id == rid,
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(outs) >= 1
            for out in outs:
                assert "林清河" not in out.content

            audits = (
                (
                    await session.execute(
                        select(AuditEventRecord).where(
                            AuditEventRecord.entity_type == "ComplianceReview",
                            AuditEventRecord.entity_id == rid,
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert len(audits) >= 1
            for aud in audits:
                assert "林清河" not in json.dumps(aud.payload, ensure_ascii=False)


def _script_shift_proposal(*, worker_id: str | None = None) -> ScriptedResponse:
    arguments = {
        "shift_record_id": "SH-20260412-101",
        "approved_hours": "5.00",
        "reason": "核对班次记录后补录",
    }
    if worker_id is not None:
        arguments["worker_id"] = worker_id
    return ScriptedResponse(
        content="",
        tool_calls=[ToolCall(id="correct-shift", name="correct_shift_record", arguments=arguments)],
        usage=TokenUsage(input_tokens=80, output_tokens=40),
    )


async def test_ticket_approval_executes_shift_correction_in_one_postgres_transaction(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            _script_shift_proposal(),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "attendance_correction",
                        "risk_level": "medium",
                        "summary": "已核对排班与实际工时",
                        "proposed_reply": (
                            "您好，已核查夜班的考勤记录，核定工时将按已确认的记录更正。"
                        ),
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=80, output_tokens=40),
            ),
        ],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        event = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-shift-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SZ-001",
                "site_code": "SZ-BAOAN-01",
                "content": "请核查我4月12日夜班下班缺卡，系统今天仍显示核定工时为零。",
                "occurred_at": "2026-04-15T10:15:00Z",
                "execution": "sync",
            },
        )
        assert event.status_code == 200, event.text
        data = event.json()
        assert data["status"] == "pending_approval"
        detail = await client.get(f"/api/v1/workspace/threads/tkt-{data['ticket_id']}")
        assert detail.status_code == 200, detail.text
        draft = detail.json()["draft"]
        assert draft["content"] == "您好，已核查夜班的考勤记录，核定工时将按已确认的记录更正。"
        (proposal,) = draft["action_proposals"]
        assert proposal["preview"]["suggested_payout_delta_cny"] == "130.00"
        assert "hours_increase_over_4" in proposal["high_impact_flags"]
        proposal_id = proposal["proposal_id"]
        url = f"/api/v1/approvals/{data['approval_request_id']}/actions"

        denied = await client.post(
            url,
            json={
                "action": "approve",
                "action_edits": {proposal_id: {"approved_hours": "6.00"}},
            },
        )
        assert denied.status_code == 422, denied.text
        async with session_factory() as session:
            shift = await session.get(ShiftRecord, "SH-20260412-101")
            approval = await session.get(ApprovalRequest, data["approval_request_id"])
            assert shift is not None and shift.version == 1
            assert approval is not None and approval.status == "pending"
            assert not (await session.scalars(select(OutboundMessageRecord))).all()
            assert not (
                await session.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.event_type == "ledger_write_executed"
                    )
                )
            ).all()
            denied_audit = await session.scalar(
                select(AuditEventRecord).where(
                    AuditEventRecord.event_type == "security_access_denied",
                    AuditEventRecord.entity_id == "correct_shift_record",
                )
            )
            assert denied_audit is not None
            assert denied_audit.actor_type == "internal_staff"


        approved = await client.post(
            url,
            json={
                "action": "approve",
                "decision_note": "复核夜班门岗签到记录",
                "action_edits": {proposal_id: {"approved_hours": "6.00"}},
            },
        )
        assert approved.status_code == 200, approved.text
        assert approved.json()["outbound_content"].startswith("【由 AI 智能助手生成】")
        assert (await client.post(url, json={"action": "approve"})).status_code == 409

    async with session_factory() as session:
        shift = await session.get(ShiftRecord, "SH-20260412-101")
        approval = await session.get(ApprovalRequest, data["approval_request_id"])
        ticket = await session.get(Ticket, data["ticket_id"])
        assert shift is not None and shift.version == 2 and str(shift.approved_hours) == "6.00"
        assert approval is not None and approval.status == "approved"
        assert ticket is not None and ticket.status == "resolved"
        events = (
            await session.scalars(
                select(AuditEventRecord).where(
                    AuditEventRecord.event_type.in_(["ledger_write_executed", "approval_approved"])
                )
            )
        ).all()
        assert {audit.event_type for audit in events} == {
            "ledger_write_executed",
            "approval_approved",
        }
        assert len(events) == 2
        ledger = next(audit for audit in events if audit.event_type == "ledger_write_executed")
        assert ledger.entity_id == shift.id
        assert ledger.actor_id == approval.decided_by_staff_id
        assert ledger.payload["source_work_item_id"] == data["ticket_id"]
        assert ledger.payload["proposal_id"] == proposal_id
        assert ledger.payload["edited_by_human"] is True
        assert ledger.payload["field_diff"]["approved_hours"] == {"before": "0.00", "after": "6.00"}
        assert ledger.payload["delta_amount_cny"] == "156.00"


async def test_copilot_confirms_rejects_and_cancels_persisted_shift_actions(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[_script_shift_proposal(worker_id="WK-SZ-001") for _ in range(4)],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        thread = await client.post("/api/v1/workspace/threads", json={"title": "复核夜班工时"})
        assert thread.status_code == 201, thread.text
        thread_id = thread.json()["id"]
        content = {"content": "请更正4月12日夜班工时"}
        action_urls: list[str] = []
        for _ in range(4):
            message = await client.post(
                f"/api/v1/workspace/copilot/{thread_id}/messages", json=content
            )
            assert message.status_code == 200, message.text
            card = message.json()["thread"]["messages"][-1]["action_confirm"]
            assert card["status"] == "pending"
            assert card["proposal"]["preview"]["suggested_payout_delta_cny"] == "130.00"
            action_urls.append(f"/api/v1/workspace/threads/{thread_id}/confirm-action/{card['id']}")

        for url, action, status in zip(
            action_urls[:2], ("reject", "cancel"), ("rejected", "cancelled"), strict=True
        ):
            resolution = await client.post(url, json={"action": action})
            assert resolution.status_code == 200, resolution.text
            card_id = url.rsplit("/", 1)[-1]
            assert [
                message["action_confirm"]["status"]
                for message in resolution.json()["thread"]["messages"]
                if message["action_confirm"] and message["action_confirm"]["id"] == card_id
            ] == [status]

        approval = {
            "action": "approve",
            "edited_fields": {"approved_hours": "7.00"},
            "decision_note": "门岗复核已签字",
        }
        assert (await client.post(action_urls[2], json=approval)).status_code == 200
        assert (await client.post(action_urls[2], json=approval)).status_code == 200
        stale = await client.post(action_urls[3], json=approval)
        assert stale.status_code == 409, stale.text
        assert "请刷新并重新核查" in stale.json()["detail"]

    async with session_factory() as session:
        shift = await session.get(ShiftRecord, "SH-20260412-101")
        assert shift is not None and shift.version == 2 and str(shift.approved_hours) == "7.00"
        audit = (
            await session.scalars(
                select(AuditEventRecord).where(
                    AuditEventRecord.event_type == "ledger_write_executed"
                )
            )
        ).one()
        assert audit.payload["source_thread_id"] == thread_id
        assert audit.payload["delta_amount_cny"] == "182.00"


async def test_compliance_review_batch_decision_atomic_commit_and_rollback(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证合规预审单批次放行/拦截的原子落盘与拦截改放行失败整体回滚。"""
    from wings.domain_ledger.models import ComplianceReview, SettlementBatch

    db_url, session_factory = eval_db
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_batch_audit",
                        name="get_settlement_batch_audit",
                        arguments={"batch_id": "BATCH-SZ-202604-02"},
                    )
                ],
                usage=TokenUsage(input_tokens=40, output_tokens=20),
            ),
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_decide_block",
                        name="decide_settlement_batch",
                        arguments={
                            "batch_id": "SB-SZ-202604-02",
                            "decision": "blocked",
                            "reason": "检出四流缺口与在册员工重叠",
                        },
                    )
                ],
                usage=TokenUsage(input_tokens=40, output_tokens=20),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "verdict": "block",
                        "risk_level": "high",
                        "summary": "高危批次建议拦截",
                        "proposed_reply": "该批次存在四流缺口及在册员工重叠，拟予以拦截。",
                        "violations": [],
                        "citations": [],
                        "previous_violation_checks": [],
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=80, output_tokens=40),
            ),
        ],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        submitted = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": f"evt-cr-batch-{uuid.uuid4().hex[:8]}",
                "client_code": "Client-SZ",
                "site_code": "SZ-BAOAN-01",
                "review_type": "settlement_batch",
                "settlement_batch_code": "BATCH-SZ-202604-02",
                "occurred_at": "2026-04-15T10:15:00Z",
                "execution": "sync",
            },
        )
        assert submitted.status_code == 200, submitted.text
        data = submitted.json()
        assert data["status"] == "pending_approval"
        detail = await client.get(f"/api/v1/workspace/threads/cr-{data['review_id']}")
        assert detail.status_code == 200, detail.text
        (proposal,) = detail.json()["draft"]["action_proposals"]
        assert proposal["tool_name"] == "decide_settlement_batch"
        proposal_id = proposal["proposal_id"]
        url = f"/api/v1/approvals/{data['approval_request_id']}/actions"

        # 将拦截改参为放行 -> 复跑红线失败 -> 整笔事务回滚
        failed = await client.post(
            url,
            json={
                "action": "approve",
                "decision_note": "尝试改为放行",
                "action_edits": {proposal_id: {"decision": "approved"}},
            },
        )
        assert failed.status_code == 422, failed.text
        async with session_factory() as session:
            batch = await session.get(SettlementBatch, "SB-SZ-202604-02")
            review = await session.get(ComplianceReview, data["review_id"])
            approval = await session.get(ApprovalRequest, data["approval_request_id"])
            assert batch is not None and batch.batch_status == "pending_review"
            assert batch.version == 1
            assert review is not None and review.status == "pending_approval"
            assert approval is not None and approval.status == "pending"
            assert not (await session.scalars(select(OutboundMessageRecord))).all()

        # 维持拦截并填写审批说明 -> 原子落盘批次、单据终态、对外答复与双维审计
        ok = await client.post(
            url,
            json={
                "action": "approve",
                "decision_note": "确认存在在册员工重叠，执行拦截",
            },
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["entity_status"] == "completed"

    async with session_factory() as session:
        batch = await session.get(SettlementBatch, "SB-SZ-202604-02")
        review = await session.get(ComplianceReview, data["review_id"])
        assert batch is not None and batch.batch_status == "blocked" and batch.version == 2
        assert review is not None and review.status == "completed" and review.verdict == "block"
        assert (
            await session.scalars(
                select(AuditEventRecord).where(
                    AuditEventRecord.event_type == "ledger_write_executed",
                    AuditEventRecord.entity_id == "SB-SZ-202604-02",
                )
            )
        ).one()


async def test_ticket_two_step_attendance_supplement_commit_idempotency_and_rollback(
    eval_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """验证两步考勤补差有序校验、联动改参、重复确认幂等及第二步失败整事务回滚。"""
    from decimal import Decimal

    from wings.domain_ledger.models import PayoutItem

    db_url, session_factory = eval_db
    two_step_script = [
        _script_shift_proposal(),
        ScriptedResponse(
            content="",
            tool_calls=[
                ToolCall(
                    id="adjust-payout",
                    name="adjust_payout_item",
                    arguments={
                        "payout_item_id": "PO-20260414-101",
                        "adjustment_type": "base_pay_supplement",
                        "delta_amount_cny": "130.00",
                        "reason": "联动考勤更正补差",
                    },
                )
            ],
            usage=TokenUsage(input_tokens=60, output_tokens=30),
        ),
        ScriptedResponse(
            content=json.dumps(
                {
                    "intent": "attendance_supplement",
                    "risk_level": "medium",
                    "summary": "两步考勤更正与结算补差",
                    "proposed_reply": "您好，已完成考勤工时更正与对应结算差额补发。",
                },
                ensure_ascii=False,
            ),
            usage=TokenUsage(input_tokens=80, output_tokens=40),
        ),
    ]
    fake = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[*two_step_script, *two_step_script],
    )
    app = _make_test_app(db_url=db_url, fake_adapter=fake)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login_staff(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 场景 A：两步成功 + 联动改参 + 重复确认幂等
        evt_a = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-twostep-ok-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SZ-001",
                "site_code": "SZ-BAOAN-01",
                "content": "请核查 SH-20260412-101 并对 PO-20260414-101 联动补差。",
                "occurred_at": "2026-04-15T10:15:00Z",
                "execution": "sync",
            },
        )
        assert evt_a.status_code == 200, evt_a.text
        data_a = evt_a.json()
        detail_a = await client.get(f"/api/v1/workspace/threads/tkt-{data_a['ticket_id']}")
        proposals_a = detail_a.json()["draft"]["action_proposals"]
        assert [p["tool_name"] for p in proposals_a] == [
            "correct_shift_record",
            "adjust_payout_item",
        ]
        p1_id, p2_id = proposals_a[0]["proposal_id"], proposals_a[1]["proposal_id"]
        url_a = f"/api/v1/approvals/{data_a['approval_request_id']}/actions"

        # 第二步触发红线（> ¥5,000）时整体回滚，第一步 ShiftRecord 不得落盘
        rb_redline = await client.post(
            url_a,
            json={
                "action": "approve",
                "decision_note": "尝试超额补差",
                "action_edits": {
                    p1_id: {"approved_hours": "6.00"},
                    p2_id: {"delta_amount_cny": "6000.00"},
                },
            },
        )
        assert rb_redline.status_code == 422, rb_redline.text
        async with session_factory() as s:
            shift = await s.get(ShiftRecord, "SH-20260412-101")
            payout = await s.get(PayoutItem, "PO-20260414-101")
            assert shift is not None and shift.version == 1
            assert payout is not None and payout.version == 1
            assert not (
                await s.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.event_type == "ledger_write_executed"
                    )
                )
            ).all()

        # 正常联动改参并一次批准完成两步落账
        ok_a = await client.post(
            url_a,
            json={
                "action": "approve",
                "decision_note": "复核考勤与补差金额无误",
                "action_edits": {
                    p1_id: {"approved_hours": "6.00"},
                    p2_id: {"delta_amount_cny": "156.00"},
                },
            },
        )
        assert ok_a.status_code == 200, ok_a.text
        assert (await client.post(url_a, json={"action": "approve"})).status_code == 409

        async with session_factory() as s:
            shift = await s.get(ShiftRecord, "SH-20260412-101")
            payout = await s.get(PayoutItem, "PO-20260414-101")
            ticket = await s.get(Ticket, data_a["ticket_id"])
            assert shift is not None and shift.version == 2 and str(shift.approved_hours) == "6.00"
            assert payout is not None and payout.version == 2
            assert payout.net_amount_cny == Decimal("364.00")
            assert ticket is not None and ticket.status == "resolved"
            ledger_audits = (
                await s.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.event_type == "ledger_write_executed"
                    )
                )
            ).all()
            assert len(ledger_audits) == 2

        # 场景 B：第二步发生并发版本冲突时整事务回滚
        evt_b = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-twostep-conflict-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SZ-001",
                "site_code": "SZ-BAOAN-01",
                "content": "再次核查 SH-20260412-101 与 PO-20260414-101。",
                "occurred_at": "2026-04-15T10:20:00Z",
                "execution": "sync",
            },
        )
        assert evt_b.status_code == 200, evt_b.text
        data_b = evt_b.json()
        # 人为推进 PayoutItem.version 制造第二步并发版本冲突
        async with session_factory() as s, s.begin():
            po = await s.get(PayoutItem, "PO-20260414-101")
            assert po is not None
            po.version += 1
        url_b = f"/api/v1/approvals/{data_b['approval_request_id']}/actions"
        conflict_b = await client.post(
            url_b,
            json={"action": "approve", "decision_note": "版本冲突回滚测试"},
        )
        assert conflict_b.status_code == 409, conflict_b.text
        async with session_factory() as s:
            shift_b = await s.get(ShiftRecord, "SH-20260412-101")
            ticket_b = await s.get(Ticket, data_b["ticket_id"])
            assert shift_b is not None and shift_b.version == 2
            assert ticket_b is not None and ticket_b.status == "pending_approval"
