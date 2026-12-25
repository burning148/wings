"""T4（#31）真实 PostgreSQL HTTP API TDD 测试：对话即操作循环与确认卡片。"""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    InMemoryTelemetryExporter,
    OutboundMessageRecord,
    PostgresSpendReader,
)
from wings.domain_ledger import (
    ComplianceReview,
    Ticket,
    TicketMessage,
    reset_sandbox_ledger,
)
from wings.model_gateway import (
    FakeLLMProviderAdapter,
    ProviderName,
    ScriptedResponse,
    TokenUsage,
    ToolCall,
)
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.platform.workspace import WorkThread, WorkThreadMessage
from wings.shared import (
    ActorRole,
    ApprovalStatus,
    ComplianceReviewStatus,
    ComplianceReviewType,
    EvidenceSourceType,
    OutboundOrigin,
    RiskLevel,
    TicketStatus,
)

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
FALLBACK_DEMO_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo"
)
CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"

FORBIDDEN_LEAKS = (
    "doubao",
    "gemini",
    "input_tokens",
    "output_tokens",
    "ttft_ms",
    "total_ms",
    "prompt_version",
    "git_sha",
    "step_spans",
    "13800001003",
    "310115199403030036",
    "6222020000001003",
    "顾长安",
)


def _resolve_test_db_url() -> str:
    env_url = os.environ.get("WINGS_EVAL_DATABASE_URL") or os.environ.get("EVAL_DATABASE_URL")
    if env_url:
        return env_url
    for candidate in (DEFAULT_EVAL_DB_URL, FALLBACK_DEMO_DB_URL):
        try:
            with psycopg.connect(to_sync_psycopg_dsn(candidate), connect_timeout=2) as conn:
                conn.execute("SELECT 1")
            return candidate
        except Exception:
            continue
    return DEFAULT_EVAL_DB_URL


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL database not reachable: {exc}")


@pytest_asyncio.fixture
async def chat_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_test_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=True, seed_staff=True)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(WorkThreadMessage))
            await session.execute(delete(WorkThread))
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_sandbox_ledger(session)
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        yield db_url, factory
    finally:
        await engine.dispose()


def _make_app(
    db_url: str,
    *,
    adapter: FakeLLMProviderAdapter | None = None,
    telemetry_exporter: InMemoryTelemetryExporter | None = None,
) -> Any:
    effective_adapter = adapter or FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        handler=build_deterministic_demo_fake_handler(),
    )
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
            ProviderName.DOUBAO_ARK: effective_adapter,
            ProviderName.GOOGLE_GEMINI: effective_adapter,
        },
        telemetry_exporter=telemetry_exporter,
        validate_gateway_on_startup=False,
    )


async def _login(client: httpx.AsyncClient, *, account: str, password: str) -> None:
    resp = await client.post("/api/v1/auth/login", json={"account": account, "password": password})
    assert resp.status_code == 200


async def _seed_pending_ticket(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    ticket_id: str,
    worker_id: str = "WK-SH-003",
    risk_level: RiskLevel = RiskLevel.MEDIUM,
    assigned_role: ActorRole = ActorRole.CASE_SPECIALIST,
    proposed_reply: str = "您好，经核查您4月11日加班2小时，我们将尽快为您核发加班补贴。",
) -> tuple[str, str]:
    now = datetime.now(tz=UTC)
    plan_id = f"DSP-{uuid.uuid4().hex[:10]}"
    appr_id = f"APR-{uuid.uuid4().hex[:10]}"
    async with session_factory() as session, session.begin():
        tkt = Ticket(
            id=ticket_id,
            worker_id=worker_id,
            client_id="CL-SH-001",
            site_id="SITE-SH-002",
            status=TicketStatus.PENDING_APPROVAL.value,
            turn_no=1,
            risk_level=risk_level.value,
            prescreen_risk_level=risk_level.value,
            city_code="SH",
            thread_id=f"th-{ticket_id}",
            created_at=now - timedelta(minutes=10),
            updated_at=now - timedelta(minutes=5),
        )
        msg = TicketMessage(
            id=f"MSG-{uuid.uuid4().hex[:10]}",
            ticket_id=ticket_id,
            turn_no=1,
            role="worker",
            content_redacted="4月11日加班2小时怎么还没发加班费，另外扣了工服费？",
            occurred_at=now - timedelta(minutes=10),
            created_at=now - timedelta(minutes=10),
        )
        plan = DispositionPlan(
            id=plan_id,
            entity_type="Ticket",
            entity_id=ticket_id,
            turn_no=1,
            risk_level=risk_level.value,
            intent="overtime_and_deduction_dispute",
            summary="已核对4月11日浦东门店班次与结算记录，存在2小时加班待核发。",
            proposed_reply=proposed_reply,
            evidence_citations=[
                {
                    "source_type": EvidenceSourceType.SHIFT_RECORD.value,
                    "record_id": "SH-20260411-003",
                    "verified_facts": {
                        "shift_date": "2026-04-11",
                        "site_code": "SH-PUDONG-02",
                        "scheduled_hours": 8.0,
                        "approved_hours": 8.0,
                        "overtime_hours": 2.0,
                        "hourly_rate_cny": 28.0,
                        "attendance_status": "normal",
                    },
                    "verification_status": "verified",
                }
            ],
            auto_closable=False,
            idempotency_key=f"plan-{ticket_id}-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=5),
        )
        appr = ApprovalRequest(
            id=appr_id,
            entity_type="Ticket",
            entity_id=ticket_id,
            turn_no=1,
            disposition_plan_id=plan_id,
            status=ApprovalStatus.PENDING.value,
            risk_level=risk_level.value,
            assigned_role=assigned_role.value,
            due_at=now + timedelta(hours=2),
            idempotency_key=f"appr-{ticket_id}-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=5),
            updated_at=now - timedelta(minutes=5),
        )
        session.add_all([tkt, msg, plan, appr])
    return f"tkt-{ticket_id}", appr_id


async def test_rewrite_draft_and_read_only_followup_never_send_outbound(
    chat_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = chat_db
    app = _make_app(db_url)
    initial_reply = "您好，经核查您4月11日加班2小时，我们将尽快为您核发加班补贴。"
    thread_id, appr_id = await _seed_pending_ticket(
        session_factory,
        ticket_id="TKT-CHAT-RW-1",
        proposed_reply=initial_reply,
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        # 未认证请求必须返回 401
        unauth = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "语气柔和点"},
        )
        assert unauth.status_code == 401

        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 空白内容必须返回 422
        blank_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "   "},
        )
        assert blank_resp.status_code == 422

        # 1. 指令含原始 PII 的改写草稿（rewrite_draft）-> 草稿已脱敏，零对外发送
        rw_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={
                "content": "语气柔和点，加上致歉和明晚18点前补发，联系人顾长安13800001003"
            },
        )
        assert rw_resp.status_code == 200
        rw_detail = rw_resp.json()["thread"]
        assert rw_detail["status"] == "pending"
        assert rw_detail["draft"] is not None
        rewritten = rw_detail["draft"]["content"]
        assert rewritten != initial_reply
        assert "2小时" in rewritten or "2 小时" in rewritten
        assert "明晚" in rewritten
        assert "13800001003" not in rewritten
        assert "顾长安" not in rewritten

        serialized_rw = json.dumps(rw_detail, ensure_ascii=False)
        for leak in FORBIDDEN_LEAKS:
            assert leak not in serialized_rw

        ai_msgs = [m for m in rw_detail["messages"] if m["sender"] == "ai"]
        assert len(ai_msgs) >= 2
        assert any("脱敏" in m["text"] or "护栏" in m["text"] for m in ai_msgs)

        # 验证未生成 OutboundMessage 且人工审批单保持待审状态
        async with session_factory() as session:
            out_cnt = (
                await session.execute(select(func.count()).select_from(OutboundMessageRecord))
            ).scalar_one()
            assert int(out_cnt) == 0
            appr_row = (
                await session.execute(
                    select(ApprovalRequest).where(ApprovalRequest.id == appr_id)
                )
            ).scalar_one()
            assert appr_row.status == ApprovalStatus.PENDING.value

        # 2. 只读追问（read_only_followup）-> 返回事实摘要卡且绝不修改待审草稿
        fu_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "再核对下扣款记录，上个月有类似情况吗？"},
        )
        assert fu_resp.status_code == 200
        fu_detail = fu_resp.json()["thread"]
        assert fu_detail["status"] == "pending"
        assert fu_detail["draft"] is not None
        assert fu_detail["draft"]["content"] == rewritten
        latest_ai = [m for m in fu_detail["messages"] if m["sender"] == "ai"][-1]
        assert latest_ai["fact_summary_card"] is not None
        assert len(latest_ai["fact_summary_card"]["items"]) >= 1
        assert latest_ai["action_confirm"] is None

        serialized_fu = json.dumps(fu_detail, ensure_ascii=False)
        for leak in FORBIDDEN_LEAKS:
            assert leak not in serialized_fu

        # 对外答复数仍为零
        async with session_factory() as session:
            out_cnt2 = (
                await session.execute(select(func.count()).select_from(OutboundMessageRecord))
            ).scalar_one()
            assert int(out_cnt2) == 0

        # 3. 未编辑文本框直接确认时，发出 AI 改写后的草稿
        conf_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/confirm",
            json={},
        )
        assert conf_resp.status_code == 200
        conf_detail = conf_resp.json()
        assert conf_detail["status"] == "resolved"
        assert "明晚" in (conf_detail["sent_summary"] or "")
        assert "13800001003" not in (conf_detail["sent_summary"] or "")


async def test_escalate_confirm_card_transfers_to_compliance_reviewer_and_locks_specialist(
    chat_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = chat_db
    app = _make_app(db_url)
    thread_id, appr_id = await _seed_pending_ticket(
        session_factory,
        ticket_id="TKT-CHAT-ESC-1",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 1. 升级指令仅生成确认卡片，暂不执行升级
        esc_cmd = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "涉及仲裁风险，请升级转交风控处理"},
        )
        assert esc_cmd.status_code == 200
        detail1 = esc_cmd.json()["thread"]
        assert detail1["status"] == "pending"
        assert detail1["read_only_reason"] is None

        confirm_msgs = [m for m in detail1["messages"] if m.get("action_confirm")]
        assert len(confirm_msgs) == 1
        card = confirm_msgs[0]["action_confirm"]
        assert card["kind"] == "escalate"
        assert card["confirm_label"] == "确认升级转交风控"
        assert card["resolved"] is False
        confirm_id = card["id"]

        # 数据库中仍须显示处置专员与待审状态
        async with session_factory() as session:
            appr_before = (
                await session.execute(
                    select(ApprovalRequest).where(ApprovalRequest.id == appr_id)
                )
            ).scalar_one()
            assert appr_before.assigned_role == ActorRole.CASE_SPECIALIST.value
            assert appr_before.status == ApprovalStatus.PENDING.value

        # 2. 点击确认操作 -> 执行 HitlApprovalService.ESCALATE
        exec_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/confirm-action/{confirm_id}"
        )
        assert exec_resp.status_code == 200
        detail2 = exec_resp.json()["thread"]
        assert detail2["status"] == "escalated"
        assert detail2["read_only_reason"]
        assert detail2["draft"] is None
        resolved_card = next(
            m["action_confirm"] for m in detail2["messages"] if m.get("action_confirm")
        )
        assert resolved_card["resolved"] is True
        assert any(m["sender"] == "system" for m in detail2["messages"])

        # 重复确认必须返回 409
        dup_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/confirm-action/{confirm_id}"
        )
        assert dup_resp.status_code in (403, 409)

        # 护栏：只读态处置专员此时不可发起变更或确认指令
        blocked_rw = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "语气柔和点改一下草稿"},
        )
        assert blocked_rw.status_code in (403, 409)

        blocked_tk = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "人工接管"},
        )
        assert blocked_tk.status_code in (403, 409)

        # 专员侧边栏：由待处理移至近期记录
        cs_list = (await client.get("/api/v1/workspace/threads")).json()
        assert all(it["id"] != thread_id for it in cs_list["pending"])
        assert any(
            it["id"] == thread_id and it["status"] == "escalated" for it in cs_list["recent"]
        )

        # 切换为风控审核员 -> 处于待处理、已升至高风险、不可再次升级
        await client.post("/api/v1/auth/logout")
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        async with session_factory() as session:
            appr_esc = (
                await session.execute(select(ApprovalRequest).where(ApprovalRequest.id == appr_id))
            ).scalar_one()
            assert appr_esc.risk_level == RiskLevel.HIGH.value

        cr_list = (await client.get("/api/v1/workspace/threads")).json()
        assert any(it["id"] == thread_id and it["status"] == "pending" for it in cr_list["pending"])

        cr_esc = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "转交风控"},
        )
        assert cr_esc.status_code == 403

        # 风控审核员办结该已升级服务工单
        cr_confirm = await client.post(f"/api/v1/workspace/threads/{thread_id}/confirm", json={})
        assert cr_confirm.status_code == 200
        assert cr_confirm.json()["status"] == "resolved"

        # 即使风控审核员已办结，处置专员视角仍必须保持只读
        await client.post("/api/v1/auth/logout")
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")
        cs_after_resolve = await client.get(f"/api/v1/workspace/threads/{thread_id}")
        assert cs_after_resolve.status_code == 200
        assert cs_after_resolve.json()["status"] == "resolved"
        assert cs_after_resolve.json()["read_only_reason"]
        cs_blocked_amend = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "刚才算错了，补发更正说明"},
        )
        assert cs_blocked_amend.status_code == 403


async def test_takeover_confirm_card_terminates_draft_without_sending(
    chat_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = chat_db
    app = _make_app(db_url)
    thread_id, appr_id = await _seed_pending_ticket(
        session_factory,
        ticket_id="TKT-CHAT-TK-1",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        tk_cmd = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "我自己电话联系零工，请人工接管"},
        )
        assert tk_cmd.status_code == 200
        detail1 = tk_cmd.json()["thread"]
        assert detail1["status"] == "pending"
        assert detail1["draft"] is not None

        card = next(m["action_confirm"] for m in detail1["messages"] if m.get("action_confirm"))
        assert card["kind"] == "takeover"
        assert card["confirm_label"] == "确认人工接管"
        assert card["resolved"] is False

        # 数据库中尚未变更为接管状态
        async with session_factory() as session:
            appr = (
                await session.execute(select(ApprovalRequest).where(ApprovalRequest.id == appr_id))
            ).scalar_one()
            assert appr.status == ApprovalStatus.PENDING.value

        # 确认人工接管
        exec_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/confirm-action/{card['id']}"
        )
        assert exec_resp.status_code == 200
        detail2 = exec_resp.json()["thread"]
        assert detail2["status"] == "human_takeover"
        assert detail2["draft"] is None
        resolved_card = next(
            m["action_confirm"] for m in detail2["messages"] if m.get("action_confirm")
        )
        assert resolved_card["resolved"] is True

        # 验证数据库状态且零对外发送
        async with session_factory() as session:
            appr_after = (
                await session.execute(select(ApprovalRequest).where(ApprovalRequest.id == appr_id))
            ).scalar_one()
            assert appr_after.status == ApprovalStatus.REJECTED_TAKEOVER.value
            tkt_after = (
                await session.execute(select(Ticket).where(Ticket.id == "TKT-CHAT-TK-1"))
            ).scalar_one()
            assert tkt_after.status == TicketStatus.HUMAN_TAKEOVER.value
            out_cnt = (
                await session.execute(select(func.count()).select_from(OutboundMessageRecord))
            ).scalar_one()
            assert int(out_cnt) == 0


async def test_post_send_amend_confirm_card_performs_append_only_reopen_and_amend(
    chat_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = chat_db
    app = _make_app(db_url)
    thread_id, _ = await _seed_pending_ticket(
        session_factory,
        ticket_id="TKT-CHAT-AMD-1",
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 先确认并发送初始答复
        conf = await client.post(f"/api/v1/workspace/threads/{thread_id}/confirm", json={})
        assert conf.status_code == 200
        assert conf.json()["status"] == "resolved"

        # 1. 发起发后更正请求 -> 仅准备确认卡片，暂不执行更正
        amd_cmd = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "刚才算错了，补发更正说明：应补发加班费56元"},
        )
        assert amd_cmd.status_code == 200
        detail1 = amd_cmd.json()["thread"]
        card = next(m["action_confirm"] for m in detail1["messages"] if m.get("action_confirm"))
        assert card["kind"] == "amend"
        assert card["confirm_label"] == "确认追加更正说明"
        assert card["resolved"] is False
        assert "56元" in card["description"]

        # 验证此时仍仅有 1 条 OutboundMessageRecord（尚未执行更正）
        async with session_factory() as session:
            outs_before = (
                (
                    await session.execute(
                        select(OutboundMessageRecord)
                        .where(OutboundMessageRecord.entity_id == "TKT-CHAT-AMD-1")
                        .order_by(OutboundMessageRecord.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            assert len(outs_before) == 1
            orig_out_id = outs_before[0].id
            orig_out_content = outs_before[0].content

        # 2. 确认追加式更正
        exec_resp = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/confirm-action/{card['id']}"
        )
        assert exec_resp.status_code == 200
        detail2 = exec_resp.json()["thread"]
        assert detail2["status"] == "resolved"
        assert len(detail2["sent_messages"]) == 2
        assert detail2["sent_messages"][0] == orig_out_content
        assert "56元" in detail2["sent_messages"][1]
        assert "56元" in (detail2["sent_summary"] or "")
        assert "【由人工专员回复】" in (detail2["sent_summary"] or "")
        resolved_card = next(
            m["action_confirm"] for m in detail2["messages"] if m.get("action_confirm")
        )
        assert resolved_card["resolved"] is True

        # 验证仅追加（Append-Only）：原对外答复未改，新增 HUMAN_AMEND 关联至原记录
        async with session_factory() as session:
            outs_after = (
                (
                    await session.execute(
                        select(OutboundMessageRecord)
                        .where(OutboundMessageRecord.entity_id == "TKT-CHAT-AMD-1")
                        .order_by(OutboundMessageRecord.created_at.asc())
                    )
                )
                .scalars()
                .all()
            )
            assert len(outs_after) == 2
            assert outs_after[0].id == orig_out_id
            assert outs_after[0].content == orig_out_content
            assert outs_after[1].origin == OutboundOrigin.HUMAN_AMEND.value
            assert outs_after[1].amended_from_message_id == orig_out_id
            assert "56元" in outs_after[1].content

            amend_audit = (
                await session.execute(
                    select(AuditEventRecord).where(
                        AuditEventRecord.entity_id == "TKT-CHAT-AMD-1",
                        AuditEventRecord.event_type == "reopen_and_amend",
                    )
                )
            ).scalar_one()
            assert amend_audit.actor_role == ActorRole.CASE_SPECIALIST.value


async def test_scripted_adapter_and_resilient_fallback_on_compliance_review(
    chat_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = chat_db
    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        cr = ComplianceReview(
            id="CR-CHAT-SCRIPT-1",
            review_code="CR-CHAT-SCRIPT-1",
            client_id="CL-SZ-001",
            site_id="SITE-SZ-001",
            review_type=ComplianceReviewType.JOB_POSTING.value,
            target_text_redacted="限35岁以下男性，入职押3天工资",
            status=ComplianceReviewStatus.PENDING_APPROVAL.value,
            risk_level=RiskLevel.HIGH.value,
            prescreen_risk_level=RiskLevel.HIGH.value,
            city_code="SZ",
            thread_id="th-cr-chat-script-1",
            created_at=now,
            updated_at=now,
        )
        plan = DispositionPlan(
            id="DSP-CR-CHAT-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            intent="compliance_review:job_posting",
            summary="招聘文案涉嫌年龄性别歧视与押扣工资。",
            proposed_reply="建议调整为：年满18周岁，身体健康即可接单，按核定工时足额结算。",
            evidence_citations=[],
            auto_closable=False,
            idempotency_key=f"cr-chat-plan-{uuid.uuid4().hex[:8]}",
            created_at=now,
        )
        appr = ApprovalRequest(
            id="APR-CR-CHAT-1",
            entity_type="ComplianceReview",
            entity_id=cr.id,
            turn_no=1,
            disposition_plan_id=plan.id,
            status=ApprovalStatus.PENDING.value,
            risk_level=RiskLevel.HIGH.value,
            assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
            due_at=now + timedelta(minutes=30),
            idempotency_key=f"cr-chat-appr-{uuid.uuid4().hex[:8]}",
            created_at=now,
            updated_at=now,
        )
        session.add_all([cr, plan, appr])

    exporter = InMemoryTelemetryExporter()
    scripted_adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            # 第 1 轮：脚本化只读追问，调用合规档案与规则检索工具
            ScriptedResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="tc_cr_profile",
                        name="get_client_compliance_profile",
                        arguments={},
                    ),
                    ToolCall(
                        id="tc_cr_rules",
                        name="search_compliance_rules",
                        arguments={"query": "押金 性别歧视"},
                    ),
                ],
                usage=TokenUsage(input_tokens=150, output_tokens=40),
            ),
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "read_only_followup",
                        "reply_text": (
                            "已核查用工企业合规档案并对照合规规则，当前属于重点关注主体，"
                            "建议维持高危合规改写标准。"
                        ),
                        "fact_summary_card": {
                            "title": "用工企业档案核查",
                            "items": [
                                {"label": "合规风险评级", "value": "重点关注", "emphasis": True},
                            ],
                        },
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=200, output_tokens=80),
            ),
        ],
    )
    app = _make_app(db_url, adapter=scripted_adapter, telemetry_exporter=exporter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="chen.mo@wings-hr.cn", password="wings-risk-123")

        # 1. 脚本化只读追问，调用企业合规档案与 search_compliance_rules
        r1 = await client.post(
            "/api/v1/workspace/threads/cr-CR-CHAT-SCRIPT-1/messages",
            json={"content": "再查一下这个用工企业的历史合规档案和对应规则"},
        )
        assert r1.status_code == 200
        d1 = r1.json()["thread"]
        assert d1["draft"]["content"] == (
            "建议调整为：年满18周岁，身体健康即可接单，按核定工时足额结算。"
        )
        assert any(ev["label"] == "合规规则" for ev in d1["evidence_items"])
        assert len(scripted_adapter.recorded_invocations) >= 1

        # 2. 脚本队列耗尽 -> 确定性兜底平滑处理改写草稿
        r2 = await client.post(
            "/api/v1/workspace/threads/cr-CR-CHAT-SCRIPT-1/messages",
            json={"content": "语气正式一点，补充提醒不收取任何押金和证件"},
        )
        assert r2.status_code == 200
        d2 = r2.json()["thread"]
        assert d2["draft"]["content"] != d1["draft"]["content"]
        assert "押金" in d2["draft"]["content"] or "证件" in d2["draft"]["content"]

        # 3. 确定性企业合规档案追问 -> 无英文 risk_tier 或反引号泄露
        r3 = await client.post(
            "/api/v1/workspace/threads/cr-CR-CHAT-SCRIPT-1/messages",
            json={"content": "再查一下历史合规档案"},
        )
        assert r3.status_code == 200
        d3 = r3.json()["thread"]
        last_ai = [m for m in d3["messages"] if m["sender"] == "ai"][-1]
        assert "`" not in last_ai["text"]
        assert "high" not in last_ai["text"].lower()
        assert "高风险" in last_ai["text"]

    async with session_factory() as session:
        cmd_traces = (
            (
                await session.execute(
                    select(AgentRunTraceRecord)
                    .where(
                        AgentRunTraceRecord.entity_type == "ThreadCommand",
                        AgentRunTraceRecord.entity_id == "CR-CHAT-SCRIPT-1",
                    )
                    .order_by(AgentRunTraceRecord.created_at.asc(), AgentRunTraceRecord.id.asc())
                )
            )
            .scalars()
            .all()
        )
        assert len(cmd_traces) == 3
        assert cmd_traces[0].input_tokens == 350
        assert cmd_traces[0].output_tokens == 120
        assert cmd_traces[0].estimated_cost_cny > 0

    daily_spend = await PostgresSpendReader(session_factory=session_factory).get_daily_spend_cny(
        datetime.now(tz=UTC)
    )
    assert daily_spend > 0
    assert any(span.name == "wings.thread_command.turn" for span in exporter.exported_spans)


async def test_guardrails_block_hallucinated_payout_high_risk_amend_and_bad_targets(
    chat_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    db_url, session_factory = chat_db
    thread_id, _ = await _seed_pending_ticket(
        session_factory,
        ticket_id="TKT-CHAT-GRD-1",
    )

    # 预置一条曾由处置专员升级的高风险已解决服务工单
    now = datetime.now(tz=UTC)
    async with session_factory() as session, session.begin():
        t_high = Ticket(
            id="TKT-CHAT-HIGH-DONE",
            worker_id="WK-SH-003",
            client_id="CL-SH-001",
            site_id="SITE-SH-002",
            status=TicketStatus.RESOLVED.value,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            prescreen_risk_level=RiskLevel.HIGH.value,
            city_code="SH",
            thread_id="th-tkt-high-done",
            created_at=now - timedelta(minutes=20),
            updated_at=now - timedelta(minutes=10),
        )
        p_high = DispositionPlan(
            id="DSP-HIGH-DONE",
            entity_type="Ticket",
            entity_id=t_high.id,
            turn_no=1,
            risk_level=RiskLevel.HIGH.value,
            intent="high_risk_dispute",
            summary="高危工伤与投诉已由风控审核员处理闭环。",
            proposed_reply="平台风控已联系站点核查处理。",
            evidence_citations=[],
            auto_closable=False,
            idempotency_key=f"plan-high-done-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=15),
        )
        a_high = ApprovalRequest(
            id="APR-HIGH-DONE",
            entity_type="Ticket",
            entity_id=t_high.id,
            turn_no=1,
            disposition_plan_id=p_high.id,
            status=ApprovalStatus.APPROVED.value,
            risk_level=RiskLevel.HIGH.value,
            assigned_role=ActorRole.COMPLIANCE_REVIEWER.value,
            decided_by_role=ActorRole.COMPLIANCE_REVIEWER.value,
            due_at=now + timedelta(minutes=30),
            idempotency_key=f"appr-high-done-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=15),
            updated_at=now - timedelta(minutes=10),
        )
        ev_esc = AuditEventRecord(
            id=f"AUD-ESC-{uuid.uuid4().hex[:8]}",
            entity_type="Ticket",
            entity_id=t_high.id,
            turn_no=1,
            event_type="approval_escalated",
            actor_role=ActorRole.CASE_SPECIALIST.value,
            payload={"from_role": "CaseSpecialist", "to_role": "ComplianceReviewer"},
            idempotency_key=f"aud-esc-{uuid.uuid4().hex[:8]}",
            created_at=now - timedelta(minutes=12),
        )
        session.add_all([t_high, p_high, a_high, ev_esc])

    hallucinating_adapter = FakeLLMProviderAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        script=[
            ScriptedResponse(
                content=json.dumps(
                    {
                        "intent": "rewrite_draft",
                        "reply_text": "已重写草稿。",
                        "rewritten_draft": (
                            "【由人工专员回复】顾长安您好，我们将额外赔偿您888元，"
                            "请联系13800001003。"
                        ),
                    },
                    ensure_ascii=False,
                ),
                usage=TokenUsage(input_tokens=150, output_tokens=60),
            )
        ],
    )
    app = _make_app(db_url, adapter=hallucinating_adapter)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        await _login(client, account="lin.xiao@wings-hr.cn", password="wings-staff-123")

        # 1. 确定性护栏拦截幻觉金额 888 元、原始 PII 及伪造 AI 标识
        rw = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/messages",
            json={"content": "语气柔和点，加上致歉"},
        )
        assert rw.status_code == 200
        draft_txt = rw.json()["thread"]["draft"]["content"]
        assert "888" not in draft_txt
        assert "13800001003" not in draft_txt
        assert "顾长安" not in draft_txt
        assert "【由人工专员回复】" not in draft_txt
        assert "2小时" in draft_txt

        # 2. 处置专员不可更正高风险已解决工作会话 -> 返回 403
        high_amd = await client.post(
            "/api/v1/workspace/threads/tkt-TKT-CHAT-HIGH-DONE/messages",
            json={"content": "刚才算错了，补发更正说明"},
        )
        assert high_amd.status_code == 403

        # 3. confirm_id 缺失 -> 返回 404
        missing_conf = await client.post(
            f"/api/v1/workspace/threads/{thread_id}/confirm-action/act-does-not-exist"
        )
        assert missing_conf.status_code == 404

        # 4. /threads/{id}/messages 拒绝 Copilot 工作会话 -> 返回 400
        cp_id = (await client.post("/api/v1/workspace/threads", json={})).json()["id"]
        cp_bad = await client.post(
            f"/api/v1/workspace/threads/{cp_id}/messages",
            json={"content": "hello"},
        )
        assert cp_bad.status_code == 400


async def test_deterministic_followup_lookup_uses_dynamic_year_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """追问考勤/结算日期窗口必须随当前年份动态计算，而非写死 2026 年。"""
    from datetime import date as real_date

    from wings.domain_ledger.tools import ToolEnvelope
    from wings.verticals.staff_copilot import thread_command

    captured: list[tuple[real_date, real_date]] = []

    class _FakeDateTime(datetime):
        @classmethod
        def now(cls, tz: Any = None) -> _FakeDateTime:
            return cls(2027, 3, 15, 8, 0, tzinfo=tz or UTC)

    class _StubWorkerTools:
        def __init__(self, _session: Any, _ctx: Any) -> None:
            pass

        async def get_worker_shift_attendance(
            self, *, date_from: real_date, date_to: real_date
        ) -> ToolEnvelope:
            captured.append((date_from, date_to))
            return ToolEnvelope(
                tool="get_worker_shift_attendance",
                as_of=_FakeDateTime.now(UTC),
                data=[],
                empty_reason=None,
                evidence_index=[],
            )

        async def get_worker_payout_breakdown(
            self, *, date_from: real_date, date_to: real_date
        ) -> ToolEnvelope:
            captured.append((date_from, date_to))
            return ToolEnvelope(
                tool="get_worker_payout_breakdown",
                as_of=_FakeDateTime.now(UTC),
                data=[],
                empty_reason=None,
                evidence_index=[],
            )

    monkeypatch.setattr(thread_command, "datetime", _FakeDateTime)
    monkeypatch.setattr(thread_command, "WorkerLedgerTools", _StubWorkerTools)

    await thread_command._deterministic_followup_lookup(  # pyright: ignore[reportPrivateUsage]
        session=None,  # type: ignore[arg-type]
        entity_type="Ticket",
        worker_id="WK-SH-001",
        client_id=None,
        settlement_batch_code=None,
    )
    assert captured == [
        (real_date(2026, 1, 1), real_date(2027, 12, 31)),
        (real_date(2026, 1, 1), real_date(2027, 12, 31)),
    ]

