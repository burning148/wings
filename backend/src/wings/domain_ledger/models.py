"""最小化只读领域台账的 SQLAlchemy 2.0 ORM 模型（3 张主数据表 + 4 张事实表）。

严格遵循 GLOSSARY.md 规范术语：
- 主数据表：用工企业（Client）、用工站点（Site）、零工（Worker）
- 只读事实表：班次记录（ShiftRecord）、结算明细（PayoutItem）、
  结算批次（SettlementBatch）、用工企业在册员工目录（ClientEmployeeDirectory）
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from wings.platform.db import JSONB_VARIANT as _JSONB_VARIANT
from wings.platform.db import WingsOrmBase as DomainLedgerBase


class Client(DomainLedgerBase):
    """B 端用工企业（`Client`）。"""

    __tablename__ = "clients"

    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    industry: Mapped[str] = mapped_column(String(64), nullable=False)
    city_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    city_name: Mapped[str] = mapped_column(String(64), nullable=False)
    legal_entity_name: Mapped[str] = mapped_column(String(128), nullable=False)
    tax_id: Mapped[str] = mapped_column(String(32), nullable=False)
    service_agreement_no: Mapped[str] = mapped_column(String(64), nullable=False)
    contract_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    settlement_cycle: Mapped[str] = mapped_column(String(32), nullable=False, default="weekly")
    risk_tier: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    historical_violation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    compliance_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    sites: Mapped[list[Site]] = relationship(back_populates="client", cascade="all, delete-orphan")
    settlement_batches: Mapped[list[SettlementBatch]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )
    employee_directory_entries: Mapped[list[ClientEmployeeDirectory]] = relationship(
        back_populates="client", cascade="all, delete-orphan"
    )


class Site(DomainLedgerBase):
    """用工企业下属的物理履约地点（用工站点 / `Site`）。"""

    __tablename__ = "sites"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    site_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    city_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    city_name: Mapped[str] = mapped_column(String(64), nullable=False)
    district: Mapped[str] = mapped_column(String(64), nullable=False)
    hourly_rate_cny: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    overtime_multiplier: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, default=Decimal("1.50")
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    client: Mapped[Client] = relationship(back_populates="sites")


class Worker(DomainLedgerBase):
    """C 端零工（`Worker`），含合成测试 PII 字段与不可逆掩码字段。"""

    __tablename__ = "workers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    worker_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    primary_city_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    primary_site_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("sites.id", ondelete="SET NULL"), nullable=True
    )

    # 仅作为台账基准真相存储的强合成测试 PII 字段；任何工具绝不可原样返回。
    real_name: Mapped[str] = mapped_column(String(64), nullable=False)
    mobile_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    id_card_no: Mapped[str] = mapped_column(String(32), nullable=False)
    bank_card_no: Mapped[str] = mapped_column(String(32), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(64), nullable=False)
    home_address: Mapped[str] = mapped_column(String(256), nullable=False)

    # 不可逆展示掩码与确定性身份重叠比对键。
    masked_name: Mapped[str] = mapped_column(String(64), nullable=False)
    masked_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    masked_bank_card: Mapped[str] = mapped_column(String(32), nullable=False)
    identity_match_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)

    engagement_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    bank_card_status: Mapped[str] = mapped_column(String(32), nullable=False, default="verified")
    onboarded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    primary_site: Mapped[Site | None] = relationship()


class SettlementBatch(DomainLedgerBase):
    """承载“四流合一”核验事实的 B 端周期性结算批次（`SettlementBatch`）。"""

    __tablename__ = "settlement_batches"

    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    batch_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    site_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("sites.id", ondelete="SET NULL"), nullable=True
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    total_amount_cny: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    worker_count: Mapped[int] = mapped_column(Integer, nullable=False)
    batch_status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending_review")

    # “四流合一”合规核验事实：
    # 1. 合同流（协议合同）
    contract_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contract_signed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contract_entity_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 2. 履约流（履约明细）
    fulfillment_records_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    fulfillment_shift_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fulfillment_verified_amount_cny: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    # 3. 资金流（资金流向主体）
    payer_entity_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fund_flow_matched: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # 4. 发票流（拟开票主体与品目）
    invoice_entity_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_category: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_tax_id: Mapped[str | None] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    client: Mapped[Client] = relationship(back_populates="settlement_batches")
    site: Mapped[Site | None] = relationship()


class ShiftRecord(DomainLedgerBase):
    """单个零工的班次排班、实际打卡与考勤事实记录（`ShiftRecord` / 班次记录）。"""

    __tablename__ = "shift_records"

    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    __table_args__ = (Index("ix_shift_records_worker_date", "worker_id", "shift_date"),)

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    worker_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    site_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("sites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    settlement_batch_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("settlement_batches.id", ondelete="SET NULL"), nullable=True
    )

    shift_date: Mapped[date] = mapped_column(Date, nullable=False)
    scheduled_start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    scheduled_end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    actual_clock_in_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    actual_clock_out_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    scheduled_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    approved_hours: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    overtime_hours: Mapped[Decimal] = mapped_column(
        Numeric(5, 2), nullable=False, default=Decimal("0.00")
    )
    attendance_status: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")
    anomaly_reason: Mapped[str | None] = mapped_column(String(256), nullable=True)

    hourly_rate_cny: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    rate_multiplier: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, default=Decimal("1.00")
    )
    overtime_multiplier: Mapped[Decimal] = mapped_column(
        Numeric(4, 2), nullable=False, default=Decimal("1.50")
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    worker: Mapped[Worker] = relationship()
    site: Mapped[Site] = relationship()


class PayoutItem(DomainLedgerBase):
    """面向单个零工的周期性结算与扣款明细记录（`PayoutItem` / 结算明细）。"""

    __tablename__ = "payout_items"

    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    __table_args__ = (
        Index("ix_payout_items_worker_period", "worker_id", "period_start", "period_end"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    worker_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    site_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("sites.id", ondelete="CASCADE"), nullable=False, index=True
    )
    settlement_batch_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("settlement_batches.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    base_pay_cny: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    overtime_pay_cny: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0.00")
    )
    gross_amount_cny: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    deduction_amount_cny: Mapped[Decimal] = mapped_column(
        Numeric(10, 2), nullable=False, default=Decimal("0.00")
    )
    deduction_details: Mapped[list[dict[str, Any]]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    net_amount_cny: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)

    payout_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending_settlement"
    )
    failure_reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    failure_reason_detail: Mapped[str | None] = mapped_column(String(256), nullable=True)
    masked_payout_receipt: Mapped[str | None] = mapped_column(String(128), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    worker: Mapped[Worker] = relationship()
    site: Mapped[Site] = relationship()


class LedgerAdjustment(DomainLedgerBase):
    """班次记录或结算明细上只追加的台账调整记录。"""

    __tablename__ = "ledger_adjustments"
    __table_args__ = (
        CheckConstraint(
            "target_entity_type IN ('ShiftRecord', 'PayoutItem')",
            name="ck_ledger_adjustments_target_entity_type",
        ),
        Index("ix_ledger_adjustments_target", "target_entity_type", "target_entity_id"),
        Index(
            "uq_ledger_adjustments_reversal_audit",
            "reversal_of_audit_event_id",
            unique=True,
            postgresql_where=text("reversal_of_audit_event_id IS NOT NULL"),
        ),
        Index(
            "uq_ledger_adjustments_reversal_adjustment",
            "reversal_of_adjustment_id",
            unique=True,
            postgresql_where=text("reversal_of_adjustment_id IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    target_entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_entity_id: Mapped[str] = mapped_column(String(64), nullable=False)
    worker_id: Mapped[str] = mapped_column(String(64), nullable=False)
    client_id: Mapped[str] = mapped_column(String(64), nullable=False)
    site_id: Mapped[str] = mapped_column(String(64), nullable=False)
    settlement_batch_id: Mapped[str | None] = mapped_column(String(64))
    adjustment_type: Mapped[str] = mapped_column(String(32), nullable=False)
    delta_hours: Mapped[Decimal | None] = mapped_column(Numeric(8, 2))
    delta_amount_cny: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    deduction_category: Mapped[str | None] = mapped_column(String(64))
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    proposal_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    approval_request_id: Mapped[str | None] = mapped_column(String(64))
    source_work_item_type: Mapped[str | None] = mapped_column(String(32))
    source_work_item_id: Mapped[str | None] = mapped_column(String(64))
    source_thread_id: Mapped[str | None] = mapped_column(String(128))
    audit_event_id: Mapped[str | None] = mapped_column(String(64))
    reversal_of_audit_event_id: Mapped[str | None] = mapped_column(String(64))
    reversal_of_adjustment_id: Mapped[str | None] = mapped_column(String(64))
    created_by_staff_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class ClientEmployeeDirectory(DomainLedgerBase):
    """用工企业正式在册员工的不可逆脱敏目录（`ClientEmployeeDirectory`）。

    不存储任何原始强 PII，仅保存不可逆 identity_match_key 摘要与 masked_name，
    用于确定性检测通过灵活用工通道结算的正式在册员工。
    """

    __tablename__ = "client_employee_directory"
    __table_args__ = (
        UniqueConstraint("client_id", "identity_match_key", name="uq_client_emp_dir_client_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    client_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    employee_ref_code: Mapped[str] = mapped_column(String(64), nullable=False)
    identity_match_key: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    masked_name: Mapped[str] = mapped_column(String(64), nullable=False)
    employment_status: Mapped[str] = mapped_column(String(32), nullable=False, default="active")
    department_tag: Mapped[str] = mapped_column(String(64), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    client: Mapped[Client] = relationship(back_populates="employee_directory_entries")


class IngestedEvent(DomainLedgerBase):
    """标准 API 事件接入的全局幂等台账（`event_id` 唯一）。"""

    __tablename__ = "ingested_events"
    __table_args__ = (
        CheckConstraint(
            "execution_mode IN ('sync', 'deferred')",
            name="ck_ingested_events_execution_mode",
        ),
        Index("ix_ingested_events_entity_turn", "entity_type", "entity_id", "turn_no"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    stream_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    thread_id: Mapped[str] = mapped_column(String(128), nullable=False)
    execution_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    response_status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_payload: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class Ticket(DomainLedgerBase):
    """C 端零工咨询与争议分诊处置单元（`Ticket` / 服务工单）。"""

    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint(
            "status IN ('processing', 'pending_approval', 'resolved', 'human_takeover')",
            name="ck_tickets_status",
        ),
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_tickets_risk_level",
        ),
        CheckConstraint(
            "prescreen_risk_level IN ('low', 'medium', 'high')",
            name="ck_tickets_prescreen_risk_level",
        ),
        Index("ix_tickets_status_risk", "status", "risk_level"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    worker_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workers.id", ondelete="CASCADE"), nullable=False, index=True
    )
    client_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("clients.id", ondelete="SET NULL"), nullable=True, index=True
    )
    site_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="processing")
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    run_claimed_turn_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    prescreen_risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    city_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    thread_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)

    latest_prescreen_payload: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    guardrail_reasons: Mapped[list[str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    cumulative_cost_cny: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )
    is_high_signal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    high_signal_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    worker: Mapped[Worker] = relationship()
    site: Mapped[Site | None] = relationship()
    messages: Mapped[list[TicketMessage]] = relationship(
        back_populates="ticket", cascade="all, delete-orphan"
    )


class TicketMessage(DomainLedgerBase):
    """关联至服务工单（Ticket）的脱敏单轮对话时间线条目。"""

    __tablename__ = "ticket_messages"
    __table_args__ = (
        CheckConstraint(
            "role IN ('worker', 'assistant', 'operator')",
            name="ck_ticket_messages_role",
        ),
        Index("ix_ticket_messages_ticket_turn", "ticket_id", "turn_no"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("tickets.id", ondelete="CASCADE"), nullable=False, index=True
    )
    turn_no: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    content_redacted: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    ticket: Mapped[Ticket] = relationship(back_populates="messages")


class ComplianceReview(DomainLedgerBase):
    """B 端用工企业合规预审单元（`ComplianceReview` / 合规预审单）。

    不可变提交单元；后续修订需创建新记录并通过 `previous_review_id` 关联，
    绝不修改历史记录。
    """

    __tablename__ = "compliance_reviews"
    __table_args__ = (
        CheckConstraint(
            "review_type IN ('job_posting', 'management_script', 'settlement_batch')",
            name="ck_compliance_reviews_review_type",
        ),
        CheckConstraint(
            "status IN ('processing', 'pending_approval', 'completed', 'human_takeover')",
            name="ck_compliance_reviews_status",
        ),
        CheckConstraint(
            "verdict IS NULL OR verdict IN ('pass', 'pass_with_edits', 'block')",
            name="ck_compliance_reviews_verdict",
        ),
        CheckConstraint(
            "risk_level IN ('low', 'medium', 'high')",
            name="ck_compliance_reviews_risk_level",
        ),
        CheckConstraint(
            "prescreen_risk_level IN ('low', 'medium', 'high')",
            name="ck_compliance_reviews_prescreen_risk_level",
        ),
        Index("ix_compliance_reviews_status_risk", "status", "risk_level"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    review_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    client_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    site_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("sites.id", ondelete="SET NULL"), nullable=True, index=True
    )
    review_type: Mapped[str] = mapped_column(String(32), nullable=False)
    target_text_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    settlement_batch_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    previous_review_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("compliance_reviews.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="processing")
    verdict: Mapped[str | None] = mapped_column(String(32), nullable=True)
    risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    prescreen_risk_level: Mapped[str] = mapped_column(String(16), nullable=False, default="low")
    city_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    thread_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)

    latest_prescreen_payload: Mapped[dict[str, Any]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=dict
    )
    guardrail_reasons: Mapped[list[str]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    violations_json: Mapped[list[dict[str, Any]]] = mapped_column(
        _JSONB_VARIANT, nullable=False, default=list
    )
    run_claimed_turn_no: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    cumulative_cost_cny: Mapped[Decimal] = mapped_column(
        Numeric(12, 6), nullable=False, default=Decimal("0")
    )
    is_high_signal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    high_signal_reason: Mapped[str | None] = mapped_column(String(128), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    client: Mapped[Client] = relationship()
    site: Mapped[Site | None] = relationship()
