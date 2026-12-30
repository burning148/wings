"""Spec 1B-T4：三级 DataScope、HITL 双重校验、自定义角色与审计真实 PG HTTP 集成测试。"""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.api.registry import build_default_tool_registry
from wings.compliance_knowledge import sync_compliance_rules
from wings.delivery_and_audit import (
    EVENT_SECURITY_ACCESS_DENIED,
    EVENT_SECURITY_BULK_QUERY,
    AuditEventRecord,
    DeliveryAuditRepository,
    SecurityAuditService,
)
from wings.domain_ledger import (
    Client,
    ClientBoundContext,
    ClientEmployeeDirectory,
    ClientLedgerTools,
    ComplianceReview,
    PayoutItem,
    SettlementBatch,
    ShiftRecord,
    Site,
    Ticket,
    TicketMessage,
    Worker,
    WorkerBoundContext,
    WorkerLedgerTools,
    get_high_risk_pending_overview,
    get_settlement_batch_summary,
    get_worker_recent_shifts_and_payouts,
    reset_sandbox_ledger,
    search_workers_read_only,
)
from wings.model_gateway import FakeLLMProviderAdapter, ProviderName
from wings.platform.agent_runtime import (
    CallerTrustScope,
    PolicyDecision,
    ToolExecutionContext,
    ToolPolicyGate,
)
from wings.platform.hitl import ApprovalRequest, DispositionPlan
from wings.platform.workspace import (
    RolePermissionRecord,
    RoleRecord,
    StaffAccount,
    StaffDataScopeRecord,
    StaffRoleRecord,
    ensure_default_staff_accounts,
    hash_password,
)
from wings.shared import ActorType, DataScope, EvidenceSourceType, PermissionCode

DEFAULT_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1b_t4"
)
REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"


def _get_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL database not reachable: {exc}")


@pytest_asyncio.fixture
async def t4_env() -> AsyncIterator[dict[str, Any]]:
    db_url = _get_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, config_dir=CONFIG_DIR, sync_rules=True, seed_staff=True)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(tz=UTC)
    tag = uuid.uuid4().hex[:8]

    async with factory() as session, session.begin():
        await sync_compliance_rules(session, config_dir=CONFIG_DIR)
        await ensure_default_staff_accounts(session)
        await reset_sandbox_ledger(session)

        # 构建 2 家测试用工企业（CLI-T4-A 含 2 站点；CLI-T4-B 含 1 站点；CLI-T4-NEW 无专员覆盖）
        cli_a = Client(
            id=f"CLI-T4A-{tag}",
            client_code=f"CL-T4A-{tag}",
            name="甲企业科技",
            industry="logistics",
            city_code="SH",
            city_name="上海",
            legal_entity_name="甲企业科技有限公司",
            tax_id=f"TAX-A-{tag}",
            service_agreement_no=f"AGR-A-{tag}",
            contract_status="active",
            settlement_cycle="weekly",
            risk_tier="low",
            historical_violation_count=0,
            compliance_notes="",
            created_at=now,
            updated_at=now,
        )
        cli_b = Client(
            id=f"CLI-T4B-{tag}",
            client_code=f"CL-T4B-{tag}",
            name="乙企业零售",
            industry="retail",
            city_code="SZ",
            city_name="深圳",
            legal_entity_name="乙企业零售有限公司",
            tax_id=f"TAX-B-{tag}",
            service_agreement_no=f"AGR-B-{tag}",
            contract_status="active",
            settlement_cycle="weekly",
            risk_tier="medium",
            historical_violation_count=1,
            compliance_notes="",
            created_at=now,
            updated_at=now,
        )
        cli_new = Client(
            id=f"CLI-T4N-{tag}",
            client_code=f"CL-T4N-{tag}",
            name="新接入未覆盖企业",
            industry="manufacturing",
            city_code="SH",
            city_name="上海",
            legal_entity_name="新接入未覆盖企业有限公司",
            tax_id=f"TAX-N-{tag}",
            service_agreement_no=f"AGR-N-{tag}",
            contract_status="active",
            settlement_cycle="weekly",
            risk_tier="low",
            historical_violation_count=0,
            compliance_notes="",
            created_at=now,
            updated_at=now,
        )
        site_a1 = Site(
            id=f"SITE-A1-{tag}",
            site_code=f"ST-A1-{tag}",
            client_id=cli_a.id,
            name="甲企业一号仓",
            city_code="SH",
            city_name="上海",
            district="浦东新区",
            hourly_rate_cny=Decimal("28.00"),
            overtime_multiplier=Decimal("1.50"),
            status="active",
            created_at=now,
        )
        site_a2 = Site(
            id=f"SITE-A2-{tag}",
            site_code=f"ST-A2-{tag}",
            client_id=cli_a.id,
            name="甲企业新增二号仓",
            city_code="SH",
            city_name="上海",
            district="闵行区",
            hourly_rate_cny=Decimal("30.00"),
            overtime_multiplier=Decimal("1.50"),
            status="active",
            created_at=now,
        )
        site_b1 = Site(
            id=f"SITE-B1-{tag}",
            site_code=f"ST-B1-{tag}",
            client_id=cli_b.id,
            name="乙企业门店",
            city_code="SZ",
            city_name="深圳",
            district="南山区",
            hourly_rate_cny=Decimal("26.00"),
            overtime_multiplier=Decimal("1.50"),
            status="active",
            created_at=now,
        )
        site_n1 = Site(
            id=f"SITE-N1-{tag}",
            site_code=f"ST-N1-{tag}",
            client_id=cli_new.id,
            name="新企业示范站",
            city_code="SH",
            city_name="上海",
            district="静安区",
            hourly_rate_cny=Decimal("25.00"),
            overtime_multiplier=Decimal("1.50"),
            status="active",
            created_at=now,
        )
        session.add_all([cli_a, cli_b, cli_new, site_a1, site_a2, site_b1, site_n1])
        await session.flush()

        # 跨两家企业履约的零工
        cross_worker = Worker(
            id=f"WK-CROSS-{tag}",
            worker_code=f"WKC-{tag}",
            real_name="跨企测试员",
            masked_name="跨**员",
            mobile_phone="13800112233",
            masked_phone="138****2233",
            id_card_no="310101199001011234",
            home_address="上海市测试路1号",
            identity_match_key=f"idkey-cross-{tag}",
            bank_card_no="6222020000112233",
            masked_bank_card="6222****2233",
            bank_name="测试银行",
            bank_card_status="verified",
            engagement_status="active",
            primary_city_code="SH",
            primary_site_id=site_b1.id,  # 主站点故意放在乙企业，测试对甲企业专员脱敏
            onboarded_at=now - timedelta(days=30),
            created_at=now,
        )
        session.add(cross_worker)
        await session.flush()

        batch_a = SettlementBatch(
            id=f"SB-A-{tag}",
            batch_code=f"BATCH-A-{tag}",
            client_id=cli_a.id,
            site_id=site_a1.id,
            period_start=date.today() - timedelta(days=7),
            period_end=date.today() - timedelta(days=1),
            total_amount_cny=Decimal("280.00"),
            worker_count=1,
            batch_status="pending_review",
            contract_no=f"CT-A-{tag}",
            contract_signed=True,
            contract_entity_name=cli_a.legal_entity_name,
            fulfillment_records_complete=True,
            fulfillment_shift_count=1,
            fulfillment_verified_amount_cny=Decimal("280.00"),
            payer_entity_name=cli_a.legal_entity_name,
            fund_flow_matched=True,
            invoice_entity_name=cli_a.legal_entity_name,
            invoice_category="灵活用工服务费",
            invoice_tax_id=cli_a.tax_id,
            created_at=now,
        )
        batch_b = SettlementBatch(
            id=f"SB-B-{tag}",
            batch_code=f"BATCH-B-{tag}",
            client_id=cli_b.id,
            site_id=site_b1.id,
            period_start=date.today() - timedelta(days=7),
            period_end=date.today() - timedelta(days=1),
            total_amount_cny=Decimal("999.00"),
            worker_count=1,
            batch_status="pending_review",
            contract_no=f"CT-B-{tag}",
            contract_signed=True,
            contract_entity_name=cli_b.legal_entity_name,
            fulfillment_records_complete=True,
            fulfillment_shift_count=1,
            fulfillment_verified_amount_cny=Decimal("999.00"),
            payer_entity_name=cli_b.legal_entity_name,
            fund_flow_matched=True,
            invoice_entity_name=cli_b.legal_entity_name,
            invoice_category="灵活用工服务费",
            invoice_tax_id=cli_b.tax_id,
            created_at=now,
        )
        session.add_all([batch_a, batch_b])
        await session.flush()

        shift_a = ShiftRecord(
            id=f"SHF-A-{tag}",
            worker_id=cross_worker.id,
            client_id=cli_a.id,
            site_id=site_a1.id,
            settlement_batch_id=batch_a.id,
            shift_date=date.today() - timedelta(days=2),
            scheduled_start_at=now - timedelta(days=2, hours=8),
            scheduled_end_at=now - timedelta(days=2),
            actual_clock_in_at=now - timedelta(days=2, hours=8),
            actual_clock_out_at=now - timedelta(days=2),
            scheduled_hours=Decimal("8.00"),
            approved_hours=Decimal("8.00"),
            overtime_hours=Decimal("0.00"),
            attendance_status="normal",
            anomaly_reason=None,
            hourly_rate_cny=Decimal("28.00"),
            rate_multiplier=Decimal("1.00"),
            overtime_multiplier=Decimal("1.50"),
            created_at=now,
        )
        shift_b = ShiftRecord(
            id=f"SHF-B-{tag}",
            worker_id=cross_worker.id,
            client_id=cli_b.id,
            site_id=site_b1.id,
            settlement_batch_id=batch_b.id,
            shift_date=date.today() - timedelta(days=1),
            scheduled_start_at=now - timedelta(days=1, hours=8),
            scheduled_end_at=now - timedelta(days=1),
            actual_clock_in_at=now - timedelta(days=1, hours=8),
            actual_clock_out_at=now - timedelta(days=1),
            scheduled_hours=Decimal("8.00"),
            approved_hours=Decimal("8.00"),
            overtime_hours=Decimal("2.00"),
            attendance_status="overtime_unpaid",
            anomaly_reason="乙企业机密加班",
            hourly_rate_cny=Decimal("26.00"),
            rate_multiplier=Decimal("1.00"),
            overtime_multiplier=Decimal("1.50"),
            created_at=now,
        )
        payout_a = PayoutItem(
            id=f"PAY-A-{tag}",
            worker_id=cross_worker.id,
            client_id=cli_a.id,
            site_id=site_a1.id,
            settlement_batch_id=batch_a.id,
            period_start=date.today() - timedelta(days=7),
            period_end=date.today() - timedelta(days=1),
            base_pay_cny=Decimal("280.00"),
            overtime_pay_cny=Decimal("0.00"),
            gross_amount_cny=Decimal("280.00"),
            deduction_amount_cny=Decimal("0.00"),
            deduction_details=[],
            net_amount_cny=Decimal("280.00"),
            payout_status="paid",
            failure_reason_code=None,
            failure_reason_detail=None,
            masked_payout_receipt="RCP-A-001",
            paid_at=now - timedelta(hours=5),
            created_at=now,
        )
        payout_b = PayoutItem(
            id=f"PAY-B-{tag}",
            worker_id=cross_worker.id,
            client_id=cli_b.id,
            site_id=site_b1.id,
            settlement_batch_id=batch_b.id,
            period_start=date.today() - timedelta(days=7),
            period_end=date.today() - timedelta(days=1),
            base_pay_cny=Decimal("999.00"),
            overtime_pay_cny=Decimal("0.00"),
            gross_amount_cny=Decimal("999.00"),
            deduction_amount_cny=Decimal("100.00"),
            deduction_details=[],
            net_amount_cny=Decimal("899.00"),
            payout_status="failed",
            failure_reason_code="SECRET_B_FAIL",
            failure_reason_detail="乙企业机密打款失败",
            masked_payout_receipt=None,
            paid_at=None,
            created_at=now,
        )
        session.add_all([shift_a, shift_b, payout_a, payout_b])
        await session.flush()

        def _make_ticket_bundle(
            tkt_id: str,
            appr_id: str,
            plan_id: str,
            client_obj: Client,
            site_obj: Site,
            msg_text: str,
            *,
            risk_level: str = "medium",
            assigned_role: str = "CaseSpecialist",
            req_perm: str = PermissionCode.APPROVAL_TICKET_STANDARD.value,
        ) -> list[Any]:
            tkt = Ticket(
                id=tkt_id,
                worker_id=cross_worker.id,
                client_id=client_obj.id,
                site_id=site_obj.id,
                city_code=client_obj.city_code,
                thread_id=f"thr-{tkt_id}",
                status="pending_approval",
                risk_level=risk_level,
                turn_no=1,
                created_at=now,
                updated_at=now,
            )
            msg = TicketMessage(
                id=f"TM-{tkt_id}",
                ticket_id=tkt_id,
                turn_no=1,
                role="worker",
                content_redacted=msg_text,
                event_id=None,
                occurred_at=now,
                created_at=now,
            )
            plan = DispositionPlan(
                id=plan_id,
                entity_type="Ticket",
                entity_id=tkt_id,
                turn_no=1,
                risk_level=risk_level,
                intent="general_inquiry",
                summary=f"摘要：{msg_text}",
                proposed_reply=f"拟答复：{msg_text}",
                evidence_citations=[],
                reconcile_action=None,
                guardrail_reasons=[],
                auto_closable=False,
                idempotency_key=f"Ticket:{tkt_id}:1:plan",
                created_at=now,
            )
            appr = ApprovalRequest(
                id=appr_id,
                entity_type="Ticket",
                entity_id=tkt_id,
                turn_no=1,
                disposition_plan_id=plan_id,
                status="pending",
                risk_level=risk_level,
                assigned_role=assigned_role,
                required_permission=req_perm,
                due_at=now + timedelta(hours=2),
                guardrail_reasons=[],
                has_new_pending_message=False,
                edited_disposition=None,
                decided_by_role=None,
                decision_note=None,
                decided_at=None,
                idempotency_key=f"Ticket:{tkt_id}:1:appr",
                created_at=now,
                updated_at=now,
            )
            return [tkt, msg, plan, appr]

        tkt_a1_id = f"TKT-A1-{tag}"
        appr_a1_id = f"APR-A1-{tag}"
        tkt_a2_id = f"TKT-A2-{tag}"
        appr_a2_id = f"APR-A2-{tag}"
        tkt_b1_id = f"TKT-B1-{tag}"
        appr_b1_id = f"APR-B1-{tag}"
        tkt_n1_id = f"TKT-N1-{tag}"
        appr_n1_id = f"APR-N1-{tag}"

        for obj in (
            _make_ticket_bundle(
                tkt_a1_id,
                appr_a1_id,
                f"DP-A1-{tag}",
                cli_a,
                site_a1,
                "甲一号专属关键词_ALPHA1",
            )
            + _make_ticket_bundle(
                tkt_a2_id,
                appr_a2_id,
                f"DP-A2-{tag}",
                cli_a,
                site_a2,
                "甲二号新增站点关键词_ALPHA2",
            )
            + _make_ticket_bundle(
                tkt_b1_id,
                appr_b1_id,
                f"DP-B1-{tag}",
                cli_b,
                site_b1,
                "乙门店机密关键词_BETA1",
            )
            + _make_ticket_bundle(
                tkt_n1_id,
                appr_n1_id,
                f"DP-N1-{tag}",
                cli_new,
                site_n1,
                "新企业未覆盖待审单_NOVEL1",
            )
        ):
            session.add(obj)

        # 合规预审单：乙企业
        cr_b_id = f"CR-B1-{tag}"
        cr_b = ComplianceReview(
            id=cr_b_id,
            review_code=f"CRC-B-{tag}",
            client_id=cli_b.id,
            site_id=site_b1.id,
            city_code="SZ",
            review_type="job_posting",
            thread_id=f"thr-{cr_b_id}",
            status="pending_approval",
            risk_level="high",
            target_text_redacted="乙企业保密招聘文案_SECRETCR",
            settlement_batch_code=None,
            violations_json=[],
            created_at=now,
            updated_at=now,
        )
        plan_cr_b = DispositionPlan(
            id=f"DP-CRB-{tag}",
            entity_type="ComplianceReview",
            entity_id=cr_b_id,
            turn_no=1,
            risk_level="high",
            intent="compliance_review",
            summary="乙企业合规预审摘要",
            proposed_reply="乙企业合规预审答复",
            evidence_citations=[],
            reconcile_action=None,
            guardrail_reasons=[],
            auto_closable=False,
            idempotency_key=f"ComplianceReview:{cr_b_id}:1:plan",
            created_at=now,
        )
        appr_cr_b = ApprovalRequest(
            id=f"APR-CRB-{tag}",
            entity_type="ComplianceReview",
            entity_id=cr_b_id,
            turn_no=1,
            disposition_plan_id=plan_cr_b.id,
            status="pending",
            risk_level="high",
            assigned_role="ComplianceReviewer",
            required_permission=PermissionCode.APPROVAL_RISK_HIGH.value,
            due_at=now + timedelta(hours=1),
            guardrail_reasons=[],
            has_new_pending_message=False,
            edited_disposition=None,
            decided_by_role=None,
            decision_note=None,
            decided_at=None,
            idempotency_key=f"ComplianceReview:{cr_b_id}:1:appr",
            created_at=now,
            updated_at=now,
        )
        session.add_all([cr_b, plan_cr_b, appr_cr_b])

        # 创建自定义角色：只含 workspace:use + ledger:read + approval:ticket:standard
        custom_role = RoleRecord(
            id=f"ROLE-CUSTOM-{tag}",
            code=f"SiteApprover_{tag}",
            name="站点自定义审批员",
            description="测试用自定义审批角色",
            is_builtin=False,
            created_at=now,
            updated_at=now,
        )
        session.add(custom_role)
        await session.flush()
        for pcode in (
            PermissionCode.WORKSPACE_USE.value,
            PermissionCode.LEDGER_READ.value,
            PermissionCode.APPROVAL_TICKET_STANDARD.value,
        ):
            session.add(
                RolePermissionRecord(
                    role_id=custom_role.id,
                    permission_code=pcode,
                    created_at=now,
                )
            )

        # 员工 1：受限至甲企业（Client 级，应自动覆盖 site_a1 和 site_a2）的自定义角色账号
        staff_a = StaffAccount(
            id=f"STF-A-{tag}",
            email=f"scoped_a_{tag}@wings-hr.cn",
            phone=None,
            display_name="甲企业自定义审批员",
            role=custom_role.code,
            password_hash=hash_password("Pass123456!"),
            is_active=True,
            auth_version=1,
            must_change_password=False,
            created_at=now,
            updated_at=now,
        )
        # 员工 2：仅限 site_a1 的站点级员工
        staff_site = StaffAccount(
            id=f"STF-S1-{tag}",
            email=f"site_a1_{tag}@wings-hr.cn",
            phone=None,
            display_name="甲一号站专员",
            role="CaseSpecialist",
            password_hash=hash_password("Pass123456!"),
            is_active=True,
            auth_version=1,
            must_change_password=False,
            created_at=now,
            updated_at=now,
        )
        # 员工 3：持有 workspace:use + ledger:read，但无审批权限（用于测缺失权限拦截）
        readonly_role = RoleRecord(
            id=f"ROLE-RO-{tag}",
            code=f"ReadOnly_{tag}",
            name="只读观察员",
            description="无审批权限",
            is_builtin=False,
            created_at=now,
            updated_at=now,
        )
        session.add(readonly_role)
        await session.flush()
        for pcode in (PermissionCode.WORKSPACE_USE.value, PermissionCode.LEDGER_READ.value):
            session.add(
                RolePermissionRecord(
                    role_id=readonly_role.id,
                    permission_code=pcode,
                    created_at=now,
                )
            )
        staff_ro = StaffAccount(
            id=f"STF-RO-{tag}",
            email=f"readonly_{tag}@wings-hr.cn",
            phone=None,
            display_name="只读员工",
            role=readonly_role.code,
            password_hash=hash_password("Pass123456!"),
            is_active=True,
            auth_version=1,
            must_change_password=False,
            created_at=now,
            updated_at=now,
        )
        session.add_all([staff_a, staff_site, staff_ro])
        await session.flush()

        session.add_all(
            [
                StaffRoleRecord(staff_id=staff_a.id, role_id=custom_role.id, created_at=now),
                StaffRoleRecord(
                    staff_id=staff_site.id, role_id="ROLE-CASE-SPECIALIST", created_at=now
                ),
                StaffRoleRecord(staff_id=staff_ro.id, role_id=readonly_role.id, created_at=now),
                StaffDataScopeRecord(
                    id=f"SDS-A-{tag}",
                    staff_id=staff_a.id,
                    scope_type="client",
                    client_id=cli_a.id,
                    site_id=None,
                    created_at=now,
                ),
                StaffDataScopeRecord(
                    id=f"SDS-S1-{tag}",
                    staff_id=staff_site.id,
                    scope_type="site",
                    client_id=cli_a.id,
                    site_id=site_a1.id,
                    created_at=now,
                ),
                StaffDataScopeRecord(
                    id=f"SDS-RO-{tag}",
                    staff_id=staff_ro.id,
                    scope_type="client",
                    client_id=cli_a.id,
                    site_id=None,
                    created_at=now,
                ),
            ]
        )

    settings = AppSettings(
        database_url=db_url,
        app_env="local",
        config_dir=CONFIG_DIR,
    )
    app = create_app(
        settings,
        validate_gateway_on_startup=False,
        llm_adapters={provider: FakeLLMProviderAdapter() for provider in ProviderName},
    )
    try:
        async with app.router.lifespan_context(app):
            yield {
                "app": app,
                "factory": factory,
                "tag": tag,
                "cli_a": cli_a.id,
                "cli_b": cli_b.id,
                "cli_new": cli_new.id,
                "site_a1": site_a1.id,
                "site_a2": site_a2.id,
                "site_b1": site_b1.id,
                "worker_id": cross_worker.id,
                "worker_code": cross_worker.worker_code,
                "batch_a": batch_a.id,
                "batch_b": batch_b.id,
                "tkt_a1": tkt_a1_id,
                "appr_a1": appr_a1_id,
                "tkt_a2": tkt_a2_id,
                "appr_a2": appr_a2_id,
                "tkt_b1": tkt_b1_id,
                "appr_b1": appr_b1_id,
                "tkt_n1": tkt_n1_id,
                "appr_n1": appr_n1_id,
                "cr_b": cr_b_id,
                "appr_cr_b": appr_cr_b.id,
                "staff_a_id": staff_a.id,
                "staff_a_email": staff_a.email,
                "staff_s1_id": staff_site.id,
                "staff_s1_email": staff_site.email,
                "staff_ro_id": staff_ro.id,
                "staff_ro_email": staff_ro.email,
                "custom_role_id": custom_role.id,
            }
    finally:
        async with factory() as clean_session, clean_session.begin():
            for sid in (staff_a.id, staff_site.id, staff_ro.id):
                row = await clean_session.get(StaffAccount, sid)
                if row is not None:
                    await clean_session.delete(row)
            for rid in (custom_role.id, readonly_role.id):
                rrow = await clean_session.get(RoleRecord, rid)
                if rrow is not None:
                    await clean_session.delete(rrow)
            for cid in (cli_a.id, cli_b.id, cli_new.id):
                crow = await clean_session.get(Client, cid)
                if crow is not None:
                    await clean_session.delete(crow)
            wrow = await clean_session.get(Worker, cross_worker.id)
            if wrow is not None:
                await clean_session.delete(wrow)
        await engine.dispose()


async def _login(client: httpx.AsyncClient, account: str, password: str) -> None:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"account": account, "password": password},
    )
    assert resp.status_code == 200, resp.text


async def test_workspace_three_tier_scope_dynamic_site_and_uncovered_warning(
    t4_env: dict[str, Any],
) -> None:
    app = t4_env["app"]
    factory: async_sessionmaker[AsyncSession] = t4_env["factory"]
    transport = httpx.ASGITransport(app=app)

    # 1. 甲企业 Client 级自定义审批员：可见 site_a1 和 site_a2，绝不可见乙企业与新企业
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, t4_env["staff_a_email"], "Pass123456!")
        list_resp = await client.get("/api/v1/workspace/threads")
        assert list_resp.status_code == 200
        body = list_resp.json()
        visible_ids = {item["entity_id"] for item in body["pending"] + body["recent"]}
        assert t4_env["tkt_a1"] in visible_ids
        assert t4_env["tkt_a2"] in visible_ids
        assert t4_env["tkt_b1"] not in visible_ids
        assert t4_env["cr_b"] not in visible_ids
        assert t4_env["tkt_n1"] not in visible_ids

        # 搜索乙企业机密关键词应零命中
        search_resp = await client.get(
            "/api/v1/workspace/threads", params={"q": "乙门店机密关键词_BETA1"}
        )
        assert search_resp.status_code == 200
        s_body = search_resp.json()
        assert s_body["pending"] == [] and s_body["recent"] == []

        # 直访越权详情 -> 403 且写入 access_denied 审计事件
        forbid_resp = await client.get(f"/api/v1/workspace/threads/tkt-{t4_env['tkt_b1']}")
        assert forbid_resp.status_code == 403

        # 直访授权详情 -> 200 且不触发未覆盖预警
        ok_resp = await client.get(f"/api/v1/workspace/threads/tkt-{t4_env['tkt_a1']}")
        assert ok_resp.status_code == 200
        assert ok_resp.json()["uncovered_scope_warning"] is False

    # 2. 动态新增甲企业 3 号站点（site_a3）：Client 级自动覆盖，Site 级员工不可见
    site_a3_id = f"SITE-A3-{t4_env['tag']}"
    tkt_a3_id = f"TKT-A3-{t4_env['tag']}"
    now = datetime.now(tz=UTC)
    async with factory() as session, session.begin():
        session.add(
            Site(
                id=site_a3_id,
                site_code=f"ST-A3-{t4_env['tag']}",
                client_id=t4_env["cli_a"],
                name="甲企业动态新增三号仓",
                city_code="SH",
                city_name="上海",
                district="嘉定区",
                hourly_rate_cny=Decimal("32.00"),
                overtime_multiplier=Decimal("1.50"),
                status="active",
                created_at=now,
            )
        )
        await session.flush()
        session.add(
            Ticket(
                id=tkt_a3_id,
                worker_id=t4_env["worker_id"],
                client_id=t4_env["cli_a"],
                site_id=site_a3_id,
                city_code="SH",
                thread_id=f"thr-{tkt_a3_id}",
                status="pending_approval",
                risk_level="medium",
                turn_no=1,
                created_at=now,
                updated_at=now,
            )
        )
        session.add(
            DispositionPlan(
                id=f"DP-A3-{t4_env['tag']}",
                entity_type="Ticket",
                entity_id=tkt_a3_id,
                turn_no=1,
                risk_level="medium",
                intent="general_inquiry",
                summary="动态三号仓工单",
                proposed_reply="拟答复三号仓",
                evidence_citations=[],
                reconcile_action=None,
                guardrail_reasons=[],
                auto_closable=False,
                idempotency_key=f"Ticket:{tkt_a3_id}:1:plan",
                created_at=now,
            )
        )
        session.add(
            ApprovalRequest(
                id=f"APR-A3-{t4_env['tag']}",
                entity_type="Ticket",
                entity_id=tkt_a3_id,
                turn_no=1,
                disposition_plan_id=f"DP-A3-{t4_env['tag']}",
                status="pending",
                risk_level="medium",
                assigned_role="CaseSpecialist",
                required_permission=PermissionCode.APPROVAL_TICKET_STANDARD.value,
                due_at=now + timedelta(hours=2),
                guardrail_reasons=[],
                has_new_pending_message=False,
                edited_disposition=None,
                decided_by_role=None,
                decision_note=None,
                decided_at=None,
                idempotency_key=f"Ticket:{tkt_a3_id}:1:appr",
                created_at=now,
                updated_at=now,
            )
        )

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, t4_env["staff_a_email"], "Pass123456!")
        r_a = await client.get("/api/v1/workspace/threads")
        ids_a = {i["entity_id"] for i in r_a.json()["pending"]}
        assert tkt_a3_id in ids_a

    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, t4_env["staff_s1_email"], "Pass123456!")
        r_s1 = await client.get("/api/v1/workspace/threads")
        ids_s1 = {i["entity_id"] for i in r_s1.json()["pending"]}
        assert t4_env["tkt_a1"] in ids_s1
        assert t4_env["tkt_a2"] not in ids_s1
        assert tkt_a3_id not in ids_s1

    # 3. 全局视野处置专员（lin.xiao）：自动兜底看到未覆盖的新企业待审单且带显式预警标记
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, "lin.xiao@wings-hr.cn", "wings-staff-123")
        r_global = await client.get("/api/v1/workspace/threads")
        assert r_global.status_code == 200
        by_eid = {i["entity_id"]: i for i in r_global.json()["pending"]}
        assert t4_env["tkt_n1"] in by_eid
        assert by_eid[t4_env["tkt_n1"]]["uncovered_scope_warning"] is True
        assert by_eid[t4_env["tkt_n1"]]["uncovered_scope_message"]
        # 已被 staff_a 覆盖的甲企业单据不触发未覆盖预警
        assert by_eid[t4_env["tkt_a1"]]["uncovered_scope_warning"] is False

        detail_n1 = await client.get(f"/api/v1/workspace/threads/tkt-{t4_env['tkt_n1']}")
        assert detail_n1.status_code == 200
        assert detail_n1.json()["uncovered_scope_warning"] is True

    # 3b. 全局视野风控审核员（chen.mo）同样持有 approval:ticket:standard，
    # 在未覆盖场景（is_uncovered=True）下应兜底看到 tkt_n1 并带预警标记，
    # 而已被覆盖的常规专员单 tkt_a1 仍保持队列隔离。
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, "chen.mo@wings-hr.cn", "wings-risk-123")
        r_cr = await client.get("/api/v1/workspace/threads")
        assert r_cr.status_code == 200
        cr_by_eid = {i["entity_id"]: i for i in r_cr.json()["pending"]}
        assert t4_env["tkt_n1"] in cr_by_eid
        assert cr_by_eid[t4_env["tkt_n1"]]["uncovered_scope_warning"] is True
        assert cr_by_eid[t4_env["tkt_n1"]]["uncovered_scope_message"]
        assert t4_env["tkt_a1"] not in cr_by_eid

    # 4. 校验越权审计落盘
    async with factory() as session:
        denials = list(
            (
                await session.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.event_type == EVENT_SECURITY_ACCESS_DENIED,
                        AuditEventRecord.entity_id == t4_env["tkt_b1"],
                    )
                )
            ).all()
        )
        assert denials, "越权直访工单详情必须写入 security_access_denied 审计事件"


async def test_hitl_custom_role_approval_forged_header_and_live_revocation(
    t4_env: dict[str, Any],
) -> None:
    app = t4_env["app"]
    factory: async_sessionmaker[AsyncSession] = t4_env["factory"]
    transport = httpx.ASGITransport(app=app)

    # 1. 只读角色无审批权限 -> 403 且零数据库写变更 + 写审计
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, t4_env["staff_ro_email"], "Pass123456!")
        resp = await client.post(
            f"/api/v1/approvals/{t4_env['appr_a1']}/actions",
            json={"action": "approve"},
        )
        assert resp.status_code == 403

    # 2. 自定义角色携带伪造 X-Wings-Actor-Role 头 -> 403 且写审计
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        await _login(client, t4_env["staff_a_email"], "Pass123456!")
        spoof = await client.post(
            f"/api/v1/approvals/{t4_env['appr_a1']}/actions",
            headers={"X-Wings-Actor-Role": "ComplianceReviewer"},
            json={"action": "approve"},
        )
        assert spoof.status_code == 403

        # 3. 跨企业审批乙企业单据 -> 403 且零写变更
        cross = await client.post(
            f"/api/v1/approvals/{t4_env['appr_b1']}/actions",
            json={"action": "approve"},
        )
        assert cross.status_code == 403

        # 4. 合法自定义角色审批甲企业单据 -> 200 成功落盘！
        ok = await client.post(
            f"/api/v1/approvals/{t4_env['appr_a1']}/actions",
            json={"action": "approve", "decision_note": "自定义角色合规审批"},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["approval_status"] == "approved"
        assert ok.json()["decided_by_staff_id"] == t4_env["staff_a_id"]
        assert ok.json()["initiated_by_actor_type"] == "system_pipeline"
        assert ok.json()["initiated_by_actor_id"] is None

        # 5. 收回自定义角色的数据域 -> 下一个请求立刻生效被拒 403（零滞留窗口）
        async with factory() as session, session.begin():
            scope_rows = list(
                (
                    await session.scalars(
                        select(StaffDataScopeRecord).where(
                            StaffDataScopeRecord.staff_id == t4_env["staff_a_id"]
                        )
                    )
                ).all()
            )
            for row in scope_rows:
                await session.delete(row)

        revoked = await client.post(
            f"/api/v1/approvals/{t4_env['appr_a2']}/actions",
            json={"action": "approve"},
        )
        assert revoked.status_code == 403

    # 验证被拒绝的审批单仍为 pending 且存在 access_denied 审计事件
    async with factory() as session:
        decided = await session.get(ApprovalRequest, t4_env["appr_a1"])
        assert decided is not None
        assert decided.decided_by_staff_id == t4_env["staff_a_id"]
        assert decided.initiated_by_actor_type == "system_pipeline"
        business_events = await DeliveryAuditRepository().list_audit_events(
            session,
            entity_type="Ticket",
            entity_id=decided.entity_id,
            actor_type=ActorType.INTERNAL_STAFF,
            actor_id=t4_env["staff_a_id"],
        )
        assert [event.event_type for event in business_events] == ["approval_approved"]
        appr_b = await session.scalar(
            select(ApprovalRequest).where(ApprovalRequest.id == t4_env["appr_b1"])
        )
        appr_a2 = await session.scalar(
            select(ApprovalRequest).where(ApprovalRequest.id == t4_env["appr_a2"])
        )
        assert appr_b is not None and appr_b.status == "pending"
        assert appr_a2 is not None and appr_a2.status == "pending"
        denial_ids = set(
            (
                await session.scalars(
                    select(AuditEventRecord.entity_id).where(
                        AuditEventRecord.event_type == EVENT_SECURITY_ACCESS_DENIED
                    )
                )
            ).all()
        )
        assert t4_env["appr_a1"] in denial_ids
        assert t4_env["appr_b1"] in denial_ids
        assert t4_env["appr_a2"] in denial_ids


async def test_internal_ai_tools_sql_scope_partial_worker_and_bulk_audit(
    t4_env: dict[str, Any],
) -> None:
    factory: async_sessionmaker[AsyncSession] = t4_env["factory"]
    scope_a = DataScope.restricted(client_ids={t4_env["cli_a"]})

    # 1. 跨企业履约零工：甲企业专员调用只读工具仅回显甲企业班次与结算明细
    async with factory() as session:
        recent = await get_worker_recent_shifts_and_payouts(
            session, t4_env["worker_code"], days=30, data_scope=scope_a
        )
        assert recent.data is not None
        assert len(recent.data["shifts"]) == 1
        assert recent.data["shifts"][0]["site_name"] == "甲企业一号仓"
        assert len(recent.data["payouts"]) == 1
        assert recent.data["payouts"][0]["net_amount_cny"] == 280.0
        # 乙企业机密信息零泄漏
        raw_json = recent.model_dump_json()
        assert "乙企业" not in raw_json
        assert "SECRET_B_FAIL" not in raw_json
        assert recent.data["worker"]["primary_site_name"] is None

        # search_workers_read_only 仅聚合甲企业记录
        searched = await search_workers_read_only(
            session, t4_env["worker_code"], data_scope=scope_a
        )
        assert len(searched.data) == 1
        assert searched.data[0]["recent_shift_count"] == 1
        assert searched.data[0]["payout_count"] == 1
        assert searched.data[0]["failed_payout_count"] == 0
        assert searched.data[0]["primary_site_code"] is None
        shift_evidence = next(
            item
            for item in searched.evidence_index
            if item.source_type == EvidenceSourceType.SHIFT_RECORD
        )
        assert shift_evidence.record_id == f"SHF-A-{t4_env['tag']}"
        assert shift_evidence.verified_facts["site_code"] == f"ST-A1-{t4_env['tag']}"
        searched_json = searched.model_dump_json()
        assert f"ST-B1-{t4_env['tag']}" not in searched_json
        assert "乙企业门店" not in searched_json

        # get_settlement_batch_summary 仅返回甲企业批次
        batches = await get_settlement_batch_summary(session, "", data_scope=scope_a)
        batch_ids = {b["batch_id"] for b in batches.data}
        assert t4_env["batch_a"] in batch_ids
        assert t4_env["batch_b"] not in batch_ids

        # get_high_risk_pending_overview 仅统计甲企业待审单
        overview = await get_high_risk_pending_overview(
            session,
            staff_role="CaseSpecialist",
            staff_permissions=frozenset({PermissionCode.APPROVAL_TICKET_STANDARD.value}),
            data_scope=scope_a,
        )
        ov_eids = {item["entity_id"] for item in overview.data["items"]}
        assert t4_env["tkt_a1"] in ov_eids
        assert t4_env["tkt_b1"] not in ov_eids
        assert t4_env["cr_b"] not in ov_eids

        # WorkerBoundContext / ClientBoundContext 同样 SQL 级硬过滤
        w_tools = WorkerLedgerTools(
            session,
            WorkerBoundContext(worker_id=t4_env["worker_id"], data_scope=scope_a),
        )
        w_shifts = await w_tools.get_worker_shift_attendance(
            date_from=date.today() - timedelta(days=30),
            date_to=date.today(),
        )
        assert len(w_shifts.data) == 1
        assert w_shifts.data[0]["site_id"] == t4_env["site_a1"]

        c_tools_b = ClientLedgerTools(
            session,
            ClientBoundContext(client_id=t4_env["cli_b"], data_scope=scope_a),
        )
        c_prof_b = await c_tools_b.get_client_compliance_profile()
        assert c_prof_b.empty_reason == "no_records_in_range"

    # 2. 通过 ToolPolicyGate 调用批量查询写 bulk_data_query 审计；合规规则保持全组织共享
    registry = build_default_tool_registry()
    audit_svc = SecurityAuditService()
    bulk_called: list[tuple[str, int]] = []

    async def on_bulk(
        tool_name: str,
        criteria: Any,
        scope_summary: Any,
        result_count: int,
    ) -> None:
        bulk_called.append((tool_name, result_count))
        async with factory() as audit_session, audit_session.begin():
            await audit_svc.record_bulk_data_query(
                audit_session,
                actor_staff_id=t4_env["staff_a_id"],
                actor_role="SiteApprover",
                tool_name=tool_name,
                query_criteria=criteria,
                data_scope_summary=scope_summary,
                result_count=result_count,
            )

    gate = ToolPolicyGate(registry)
    ctx_a = ToolExecutionContext(
        trust_scope=CallerTrustScope.INTERNAL_STAFF,
        staff_account_id=t4_env["staff_a_id"],
        staff_permissions=frozenset(
            {PermissionCode.WORKSPACE_USE.value, PermissionCode.LEDGER_READ.value}
        ),
        data_scope=scope_a,
        on_bulk_query=on_bulk,
    )
    async with factory() as session:
        # 批量零工检索 -> 落盘 bulk_data_query
        v1, r1 = await gate.invoke(
            tool_name="search_workers_read_only",
            ctx=ctx_a,
            session=session,
            raw_arguments={"query": t4_env["worker_code"]},
        )
        assert v1.decision == PolicyDecision.AUTO_ALLOW and r1 is not None

        # 批量结算批次汇总 -> 落盘 bulk_data_query
        v2, r2 = await gate.invoke(
            tool_name="get_settlement_batch_summary",
            ctx=ctx_a,
            session=session,
            raw_arguments={"query": ""},
        )
        assert v2.decision == PolicyDecision.AUTO_ALLOW and r2 is not None

        # 越权直接查询乙企业合规档案 -> 策略拒绝 DENY
        v3, r3 = await gate.invoke(
            tool_name="get_client_compliance_profile",
            ctx=ctx_a,
            session=session,
            raw_arguments={"client_id": t4_env["cli_b"]},
        )
        assert v3.decision == PolicyDecision.DENY and r3 is None

        # 合规规则知识库不受数据域限制 -> 受限员工仍可正常检索！
        v4, r4 = await gate.invoke(
            tool_name="search_compliance_rules",
            ctx=ctx_a,
            session=session,
            raw_arguments={"query": "加班", "city_code": "SH"},
        )
        assert v4.decision == PolicyDecision.AUTO_ALLOW
        assert r4 is not None and r4.ok is True and len(r4.evidence_items) > 0

    assert {name for name, _ in bulk_called} == {
        "search_workers_read_only",
        "get_settlement_batch_summary",
    }
    async with factory() as session:
        bulk_rows = list(
            (
                await session.scalars(
                    select(AuditEventRecord).where(
                        AuditEventRecord.event_type == EVENT_SECURITY_BULK_QUERY
                    )
                )
            ).all()
        )
        bulk_tools = {row.payload.get("tool_name") for row in bulk_rows}
        assert "search_workers_read_only" in bulk_tools
        assert "get_settlement_batch_summary" in bulk_tools


async def test_multi_role_staff_header_matches_any_assigned_role(
    t4_env: dict[str, Any],
) -> None:
    """多角色账号携带自身已持有的 X-Wings-Actor-Role 头时不得误判为伪造冲突。"""
    app = t4_env["app"]
    factory: async_sessionmaker[AsyncSession] = t4_env["factory"]
    tag = t4_env["tag"]
    now = datetime.now(UTC)
    dual_id = f"STF-DUAL-{tag}"
    dual_email = f"dual_{tag}@wings-hr.cn"

    async with factory() as session, session.begin():
        session.add(
            StaffAccount(
                id=dual_id,
                email=dual_email,
                phone=None,
                display_name="双角色审批员",
                role="ComplianceReviewer",
                password_hash=hash_password("Pass123456!"),
                is_active=True,
                auth_version=1,
                must_change_password=False,
                created_at=now,
                updated_at=now,
            )
        )
        await session.flush()
        session.add_all(
            [
                StaffRoleRecord(
                    staff_id=dual_id,
                    role_id="ROLE-CASE-SPECIALIST",
                    created_at=now,
                ),
                StaffRoleRecord(
                    staff_id=dual_id,
                    role_id="ROLE-COMPLIANCE-REVIEWER",
                    created_at=now,
                ),
                StaffDataScopeRecord(
                    id=f"SDS-DUAL-{tag}",
                    staff_id=dual_id,
                    scope_type="all",
                    client_id=None,
                    site_id=None,
                    created_at=now,
                ),
            ]
        )

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            await _login(client, dual_email, "Pass123456!")
            # 尽管 staff.role 默认投影为优先级更高的 ComplianceReviewer，
            # 该员工同时持有 CaseSpecialist，携带该头不得被 403 误拒。
            resp = await client.post(
                f"/api/v1/approvals/{t4_env['appr_a2']}/actions",
                headers={"X-Wings-Actor-Role": "CaseSpecialist"},
                json={"action": "approve", "decision_note": "双角色合法审批"},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["approval_status"] == "approved"
    finally:
        async with factory() as session, session.begin():
            row = await session.get(StaffAccount, dual_id)
            if row is not None:
                await session.delete(row)


async def test_client_ledger_tools_site_scope_filters_overlap_and_directory_count(
    t4_env: dict[str, Any],
) -> None:
    """站点级（site）授权调用 ClientLedgerTools 时不得泄漏同企业其他站点重叠或全企统计。"""
    factory: async_sessionmaker[AsyncSession] = t4_env["factory"]
    tag = t4_env["tag"]
    now = datetime.now(UTC)

    other_worker_id = f"WK-A2-{tag}"
    cross_site_batch_id = f"SB-CS-{tag}"
    other_shift_id = f"SHF-A2-{tag}"
    other_payout_id = f"PO-A2-{tag}"
    dir_id = f"CED-A2-{tag}"

    async with factory() as session, session.begin():
        other_worker = Worker(
            id=other_worker_id,
            worker_code=f"WKA2-{tag}",
            real_name="二号站重叠员",
            masked_name="二**员",
            mobile_phone="13800998877",
            masked_phone="138****8877",
            id_card_no="310101199202022345",
            home_address="上海市测试路2号",
            identity_match_key=f"idkey-a2-{tag}",
            bank_card_no="6222020000998877",
            masked_bank_card="6222****8877",
            bank_name="测试银行",
            bank_card_status="verified",
            engagement_status="active",
            primary_city_code="SH",
            primary_site_id=t4_env["site_a2"],
            onboarded_at=now - timedelta(days=20),
            created_at=now,
        )
        session.add(other_worker)
        await session.flush()

        # 主站点归属 site_a1（对 site_a1 员工可见），但内部夹带 site_a2 的重叠记录
        cross_site_batch = SettlementBatch(
            id=cross_site_batch_id,
            batch_code=f"BATCH-CS-{tag}",
            client_id=t4_env["cli_a"],
            site_id=t4_env["site_a1"],
            period_start=date.today() - timedelta(days=7),
            period_end=date.today() - timedelta(days=1),
            total_amount_cny=Decimal("300.00"),
            worker_count=1,
            batch_status="pending_review",
            contract_no=f"CT-CS-{tag}",
            contract_signed=True,
            contract_entity_name="甲用工企业有限公司",
            fulfillment_records_complete=True,
            fulfillment_shift_count=1,
            fulfillment_verified_amount_cny=Decimal("300.00"),
            payer_entity_name="甲用工企业有限公司",
            fund_flow_matched=True,
            invoice_entity_name="甲用工企业有限公司",
            invoice_category="灵活用工服务费",
            invoice_tax_id="91310000TESTA",
            created_at=now,
        )
        session.add(cross_site_batch)
        await session.flush()

        session.add(
            ShiftRecord(
                id=other_shift_id,
                worker_id=other_worker_id,
                client_id=t4_env["cli_a"],
                site_id=t4_env["site_a2"],
                settlement_batch_id=cross_site_batch_id,
                shift_date=date.today() - timedelta(days=2),
                scheduled_start_at=now - timedelta(days=2, hours=8),
                scheduled_end_at=now - timedelta(days=2),
                actual_clock_in_at=now - timedelta(days=2, hours=8),
                actual_clock_out_at=now - timedelta(days=2),
                scheduled_hours=Decimal("8.00"),
                approved_hours=Decimal("8.00"),
                overtime_hours=Decimal("0.00"),
                attendance_status="normal",
                anomaly_reason=None,
                hourly_rate_cny=Decimal("30.00"),
                rate_multiplier=Decimal("1.00"),
                overtime_multiplier=Decimal("1.50"),
                created_at=now,
            )
        )
        session.add(
            PayoutItem(
                id=other_payout_id,
                settlement_batch_id=cross_site_batch_id,
                worker_id=other_worker_id,
                client_id=t4_env["cli_a"],
                site_id=t4_env["site_a2"],
                period_start=date.today() - timedelta(days=7),
                period_end=date.today() - timedelta(days=1),
                base_pay_cny=Decimal("300.00"),
                overtime_pay_cny=Decimal("0.00"),
                gross_amount_cny=Decimal("300.00"),
                deduction_amount_cny=Decimal("0.00"),
                deduction_details=[],
                net_amount_cny=Decimal("300.00"),
                payout_status="pending",
                failure_reason_code=None,
                failure_reason_detail=None,
                masked_payout_receipt=None,
                paid_at=None,
                created_at=now,
            )
        )
        session.add(
            ClientEmployeeDirectory(
                id=dir_id,
                client_id=t4_env["cli_a"],
                employee_ref_code=f"EMP-A2-{tag}",
                identity_match_key=other_worker.identity_match_key,
                masked_name=other_worker.masked_name,
                employment_status="active",
                department_tag="二号站保密部",
                effective_from=date.today() - timedelta(days=100),
                effective_to=None,
                created_at=now,
            )
        )

    scope_site_a1 = DataScope.from_grants([("site", t4_env["cli_a"], t4_env["site_a1"])])
    async with factory() as session:
        c_tools = ClientLedgerTools(
            session,
            ClientBoundContext(client_id=t4_env["cli_a"], data_scope=scope_site_a1),
        )
        # 批次主站点对 site_a1 员工可见，但子查询必须过滤掉 site_a2 的重叠员工明细
        audit_env = await c_tools.get_settlement_batch_audit(batch_id=cross_site_batch_id)
        assert len(audit_env.data) == 1
        assert audit_env.data[0]["active_employee_overlap_count"] == 0
        assert audit_env.data[0]["active_employee_overlaps"] == []

        # 站点级员工查询企业合规画像时，不得暴露全企业级在册员工数
        prof_env = await c_tools.get_client_compliance_profile()
        assert prof_env.empty_reason is None
        assert prof_env.data["active_formal_employee_directory_count"] is None

