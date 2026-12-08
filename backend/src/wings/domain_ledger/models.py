"""SQLAlchemy 2.0 ORM models for the minimal read-only domain ledger (3 master + 4 fact tables).

Follows canonical GLOSSARY.md terminology strictly:
- Master tables: Client, Site, Worker
- Read-only fact tables: ShiftRecord, PayoutItem, SettlementBatch, ClientEmployeeDirectory
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class DomainLedgerBase(DeclarativeBase):
    """Declarative base for domain_ledger tables in PostgreSQL `public` schema."""


_JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")


class Client(DomainLedgerBase):
    """B-side employing enterprise (`Client` / 用工企业)."""

    __tablename__ = "clients"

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
    """Physical fulfillment location under a Client (`Site` / 用工站点)."""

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
    """C-side flex worker (`Worker` / 零工) with synthetic PII + irreversible masks."""

    __tablename__ = "workers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    worker_code: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    primary_city_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    primary_site_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("sites.id", ondelete="SET NULL"), nullable=True
    )

    # Strong synthetic PII fields stored solely as ledger ground truth; NEVER returned raw by tools.
    real_name: Mapped[str] = mapped_column(String(64), nullable=False)
    mobile_phone: Mapped[str] = mapped_column(String(32), nullable=False)
    id_card_no: Mapped[str] = mapped_column(String(32), nullable=False)
    bank_card_no: Mapped[str] = mapped_column(String(32), nullable=False)
    bank_name: Mapped[str] = mapped_column(String(64), nullable=False)
    home_address: Mapped[str] = mapped_column(String(256), nullable=False)

    # Irreversible display masks and deterministic identity overlap comparison key.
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
    """B-side periodic settlement batch carrying Four-Flow facts (`SettlementBatch` / 结算批次)."""

    __tablename__ = "settlement_batches"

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

    # Four-Flow Consistency ("四流合一") facts:
    # 1. Contract flow (协议合同)
    contract_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contract_signed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contract_entity_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 2. Fulfillment flow (履约明细)
    fulfillment_records_complete: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    fulfillment_shift_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fulfillment_verified_amount_cny: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00")
    )
    # 3. Fund flow (资金流向主体)
    payer_entity_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    fund_flow_matched: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # 4. Invoice flow (拟开票主体与品目)
    invoice_entity_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_category: Mapped[str | None] = mapped_column(String(128), nullable=True)
    invoice_tax_id: Mapped[str | None] = mapped_column(String(32), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    client: Mapped[Client] = relationship(back_populates="settlement_batches")
    site: Mapped[Site | None] = relationship()


class ShiftRecord(DomainLedgerBase):
    """Single Worker shift schedule, clock-in/out & attendance facts (`ShiftRecord` / 班次记录)."""

    __tablename__ = "shift_records"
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
    """Per-Worker periodic settlement & deduction breakdown (`PayoutItem` / 结算明细)."""

    __tablename__ = "payout_items"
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


class ClientEmployeeDirectory(DomainLedgerBase):
    """Irreversible masked directory of a Client's formal employees (`ClientEmployeeDirectory`).

    Stores zero raw strong PII — only an irreversible identity_match_key digest and masked_name
    for deterministic detection of formal employees routed through flex-work payout channels.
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
