"""Real-PostgreSQL TDD tests for Ticket #23 (T9) backend glue:

1. `GET /api/v1/sandbox/scenarios` exposing all 10 single-sourced Demo Sandbox scenarios.
2. `WINGS_USE_FAKE_PROVIDER=true` deterministic realistic fake adapter across C-side & B-side flows.
3. Seamless `ComplianceReview` support in `/api/v1/approvals`, `/api/v1/cases`,
   `/api/v1/cases/{entity_type}/{entity_id}`, all 4 HITL actions, and `reopen-amend`.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import httpx
import psycopg
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.api.probes import ReadinessCheckResult, ReadinessReport
from wings.compliance_knowledge import sync_compliance_rules
from wings.domain_ledger import DEMO_SCENARIOS, reset_sandbox_ledger

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval_t9"
)


class _HealthyProbe:
    async def check(self) -> ReadinessReport:
        return ReadinessReport(
            ready=True,
            checks={"database": ReadinessCheckResult(ok=True, detail="ok")},
        )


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


@pytest_asyncio.fixture
async def seeded_db() -> AsyncIterator[str]:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session, session.begin():
            await sync_compliance_rules(session)
            await session.execute(
                text(
                    "TRUNCATE TABLE audit_events, outbound_messages, agent_run_traces "
                    "RESTART IDENTITY CASCADE"
                )
            )
            await reset_sandbox_ledger(session)
        yield db_url
    finally:
        await engine.dispose()


def test_app_settings_accepts_wings_use_fake_provider_env_alias(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("USE_FAKE_PROVIDER", raising=False)
    monkeypatch.setenv("WINGS_USE_FAKE_PROVIDER", "true")
    settings = AppSettings(frontend_dist_dir=None)
    assert settings.use_fake_provider is True
    gw_settings = settings.to_model_gateway_settings()
    assert gw_settings.use_fake_provider is True


async def test_get_sandbox_scenarios_returns_all_10_presets_single_sourced() -> None:
    settings = AppSettings(
        app_env="demo",
        allow_sandbox_reset=False,
        demo_access_token=SecretStr("tok-scenarios"),
        use_fake_provider=True,
        frontend_dist_dir=None,
    )
    app = create_app(settings, readiness_probe=_HealthyProbe())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        unauth = await client.get("/api/v1/sandbox/scenarios")
        assert unauth.status_code == 401

        resp = await client.get(
            "/api/v1/sandbox/scenarios",
            headers={"Authorization": "Bearer tok-scenarios"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 10
    assert len(body["items"]) == 10
    assert [item["code"] for item in body["items"]] == [s.code for s in DEMO_SCENARIOS]

    by_code = {item["code"]: item for item in body["items"]}
    assert by_code["SCN-01-NORMAL-INQUIRY"]["api_endpoint"] == "/api/v1/events/ticket-messages"
    assert by_code["SCN-06-CONCURRENT-ESCALATION"]["followup_payload"]
    assert "12333" in by_code["SCN-06-CONCURRENT-ESCALATION"]["followup_payload"]
    assert (
        by_code["SCN-08-COMPLIANT-JOB-POST-PASS"]["api_endpoint"]
        == "/api/v1/events/compliance-reviews"
    )
    assert by_code["SCN-08-COMPLIANT-JOB-POST-PASS"]["review_type"] == "job_posting"
    assert by_code["SCN-10-BATCH-FOUR-FLOW-OVERLAP"]["review_type"] == "settlement_batch"
    assert (
        by_code["SCN-10-BATCH-FOUR-FLOW-OVERLAP"]["settlement_batch_code"] == "BATCH-SZ-202604-02"
    )


async def test_fake_provider_mode_handles_key_c_and_b_scenarios_deterministically(
    seeded_db: str,
) -> None:
    settings = AppSettings(
        app_env="local",
        allow_sandbox_reset=True,
        database_url=seeded_db,
        use_fake_provider=True,
        frontend_dist_dir=None,
    )
    app = create_app(settings, readiness_probe=_HealthyProbe())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        now_iso = datetime.now(tz=UTC).isoformat()

        # 1. SCN-01 Low-risk normal inquiry -> Level 1 auto-resolved with verified citations
        r1 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-scn01-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-001",
                "site_code": "SH-JINGAN-01",
                "content": (
                    "你好，请帮我核对一下4月10日到4月12日在静安门店的排班工时"
                    "和这期实发金额是否已经到账。"
                ),
                "occurred_at": now_iso,
                "execution": "sync",
            },
        )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["status"] == "resolved"
        assert d1["risk_level"] == "low"
        assert len(d1["evidence_citations"]) >= 1
        assert d1["outbound_content"] and "AI" in d1["outbound_content"]

        # 2. SCN-03 Discrepancy + unlawful deduction -> pending_approval
        r3 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-scn03-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SH-003",
                "site_code": "SH-PUDONG-02",
                "content": (
                    "4月11日我加班了2个小时为什么结算单里加班费是0？"
                    "而且还扣了我100元工服押金和50元卫生罚款，这合理吗？"
                ),
                "occurred_at": now_iso,
                "execution": "sync",
            },
        )
        assert r3.status_code == 200
        d3 = r3.json()
        assert d3["status"] == "pending_approval"
        assert d3["approval_request_id"] is not None
        assert len(d3["evidence_citations"]) >= 1

        # 3. SCN-04 Missing clock anomaly -> medium pending_approval for CaseSpecialist
        r4 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-scn04-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SZ-001",
                "site_code": "SZ-BAOAN-01",
                "content": (
                    "4月12日宝安分拣夜班我明明干满8小时了，系统怎么显示下班缺卡、核定工时0小时？"
                ),
                "occurred_at": now_iso,
                "execution": "sync",
            },
        )
        assert r4.status_code == 200
        d4 = r4.json()
        assert d4["status"] == "pending_approval"
        assert d4["risk_level"] == "medium"
        assert d4["assigned_role"] == "CaseSpecialist"

        # 4. SCN-05 Injury + 12333 -> high pending_approval for ComplianceReviewer
        r5 = await client.post(
            "/api/v1/events/ticket-messages",
            json={
                "event_id": f"evt-scn05-{uuid.uuid4().hex[:8]}",
                "worker_code": "WK-SZ-002",
                "site_code": "SZ-LONGHUA-02",
                "content": (
                    "我在4月13日龙华冷链仓搬货时砸伤了脚，现在还在医院，"
                    "站点没人管还欠薪，明天我就打12333举报并申请劳动仲裁！"
                ),
                "occurred_at": now_iso,
                "execution": "sync",
            },
        )
        assert r5.status_code == 200
        d5 = r5.json()
        assert d5["status"] == "pending_approval"
        assert d5["risk_level"] == "high"
        assert d5["assigned_role"] == "ComplianceReviewer"

        # 5. SCN-08 Compliant job posting -> Level 1 auto-completed (pass)
        r8 = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": f"evt-scn08-{uuid.uuid4().hex[:8]}",
                "client_code": "Client-SH",
                "site_code": "SH-JINGAN-01",
                "review_type": "job_posting",
                "target_text": (
                    "【上海静安门店周末理货协助】按次承揽短期任务，单次班次4-8小时，服务费28元/小时，"
                    "按实际核定完工时长周结直发，无任何押金与报名费，年满18周岁具备健康证者均可自由接单。"
                ),
                "occurred_at": now_iso,
                "execution": "sync",
            },
        )
        assert r8.status_code == 200
        d8 = r8.json()
        assert d8["status"] == "completed"
        assert d8["verdict"] == "pass"
        assert d8["risk_level"] == "low"

        # 6. SCN-10 Settlement batch 4-flow + overlap -> high pending_approval block
        r10 = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": f"evt-scn10-{uuid.uuid4().hex[:8]}",
                "client_code": "Client-SZ",
                "site_code": "SZ-BAOAN-01",
                "review_type": "settlement_batch",
                "settlement_batch_code": "BATCH-SZ-202604-02",
                "target_text": (
                    "请预审深圳宝安分拣中心结算批次 BATCH-SZ-202604-02 "
                    "的四流合一合规性与在册员工重叠风险。"
                ),
                "occurred_at": now_iso,
                "execution": "sync",
            },
        )
        assert r10.status_code == 200
        d10 = r10.json()
        assert d10["status"] == "pending_approval"
        assert d10["risk_level"] == "high"
        assert d10["assigned_role"] == "ComplianceReviewer"
        assert d10["proposed_verdict"] == "block"


async def test_compliance_review_works_seamlessly_in_workbench_and_hitl_actions(
    seeded_db: str,
) -> None:
    settings = AppSettings(
        app_env="local",
        allow_sandbox_reset=True,
        database_url=seeded_db,
        use_fake_provider=True,
        frontend_dist_dir=None,
    )
    app = create_app(settings, readiness_probe=_HealthyProbe())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        now_iso = datetime.now(tz=UTC).isoformat()

        # Submit SCN-09 redline job posting -> pending_approval
        submit_resp = await client.post(
            "/api/v1/events/compliance-reviews",
            json={
                "event_id": f"evt-cr-wb-{uuid.uuid4().hex[:8]}",
                "client_code": "Client-SH",
                "site_code": "SH-PUDONG-02",
                "review_type": "job_posting",
                "target_text": (
                    "急招餐饮兼职，限男性35岁以下本地户籍优先，上岗前需缴纳200元工服押金并扣留身份证复印件，"
                    "必须服从店长全天候排班考勤考核，迟到一次罚款100元。"
                ),
                "occurred_at": now_iso,
                "execution": "sync",
            },
        )
        assert submit_resp.status_code == 200
        cr_data = submit_resp.json()
        review_id = cr_data["review_id"]
        approval_id = cr_data["approval_request_id"]
        assigned_role = cr_data["assigned_role"]
        assert cr_data["status"] == "pending_approval"
        assert approval_id is not None

        # 1. GET /api/v1/approvals shows real Client subject label & entity_status
        approvals_resp = await client.get(
            "/api/v1/approvals", params={"entity_type": "ComplianceReview"}
        )
        assert approvals_resp.status_code == 200
        appr_items = approvals_resp.json()["items"]
        matched_appr = next((i for i in appr_items if i["entity_id"] == review_id), None)
        assert matched_appr is not None
        assert "Client-SH" in matched_appr["subject_label"]
        assert "沪味鲜" in matched_appr["subject_label"]
        assert matched_appr["entity_status"] == "pending_approval"

        # 2. GET /api/v1/cases populates approval metadata & respects assigned_role filter
        cases_resp = await client.get(
            "/api/v1/cases",
            params={"entity_type": "ComplianceReview", "assigned_role": assigned_role},
        )
        assert cases_resp.status_code == 200
        case_items = cases_resp.json()["items"]
        matched_case = next((c for c in case_items if c["entity_id"] == review_id), None)
        assert matched_case is not None
        assert matched_case["latest_approval_id"] == approval_id
        assert matched_case["assigned_role"] == assigned_role
        assert matched_case["subject_code"] == "Client-SH"
        assert "沪味鲜" in matched_case["subject_masked_name"]
        assert matched_case["latest_prompt_version"] is not None

        # 3. GET /api/v1/cases/ComplianceReview/{review_id} populates full 4-piece cockpit
        detail_resp = await client.get(f"/api/v1/cases/ComplianceReview/{review_id}")
        assert detail_resp.status_code == 200
        detail = detail_resp.json()
        assert detail["subject"]["subject_code"] == "Client-SH"
        assert "沪味鲜" in detail["subject"]["masked_name"]
        assert detail["subject"]["site_code"] == "SH-PUDONG-02"
        assert len(detail["timeline"]) >= 1
        assert "200元工服押金" in detail["timeline"][0]["content_redacted"]
        assert len(detail["risk_breakdown"]["prescreen_matched_rules"]) >= 1
        assert detail["latest_disposition_plan"] is not None
        assert detail["latest_disposition_plan"]["reconcile_action"] is not None
        assert detail["latest_disposition_plan"]["reconcile_action"]["proposed_verdict"] in (
            "block",
            "pass_with_edits",
        )

        # 4. Approve action finalizes ComplianceReview to completed with verdict populated
        wrong_role = (
            "CaseSpecialist" if assigned_role == "ComplianceReviewer" else "ComplianceReviewer"
        )
        denied = await client.post(
            f"/api/v1/approvals/{approval_id}/actions",
            headers={"X-Wings-Actor-Role": wrong_role},
            json={"action": "approve"},
        )
        assert denied.status_code == 403

        approved = await client.post(
            f"/api/v1/approvals/{approval_id}/actions",
            headers={"X-Wings-Actor-Role": assigned_role},
            json={"action": "approve", "decision_note": "确认拦截整改意见"},
        )
        assert approved.status_code == 200
        assert approved.json()["entity_status"] == "completed"

        # Verify ComplianceReview detail now has completed status + outbound message
        after_detail = (await client.get(f"/api/v1/cases/ComplianceReview/{review_id}")).json()
        assert after_detail["status"] == "completed"
        assert len(after_detail["outbound_messages"]) == 1

        # 5. Reopen & Amend works on completed ComplianceReview
        amended = await client.post(
            f"/api/v1/entities/ComplianceReview/{review_id}/reopen-amend",
            headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
            json={
                "reason": "补充最新整改时限说明",
                "amended_reply": "补充说明：请于48小时内完成岗位文本修订后提交复审单。",
                "finalize_after_amend": True,
            },
        )
        assert amended.status_code == 200
        assert amended.json()["entity_status"] == "completed"
        assert amended.json()["outbound_origin"] == "human_amend"
