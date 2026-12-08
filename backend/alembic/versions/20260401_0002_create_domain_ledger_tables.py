"""Create minimal read-only domain_ledger tables (3 master + 4 fact tables).

Revision ID: 20260401_0002
Revises: 20260401_0001
Create Date: 2026-04-01 00:02:00
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20260401_0002"
down_revision: str | Sequence[str] | None = "20260401_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "clients",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("client_code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("industry", sa.String(length=64), nullable=False),
        sa.Column("city_code", sa.String(length=32), nullable=False),
        sa.Column("city_name", sa.String(length=64), nullable=False),
        sa.Column("legal_entity_name", sa.String(length=128), nullable=False),
        sa.Column("tax_id", sa.String(length=32), nullable=False),
        sa.Column("service_agreement_no", sa.String(length=64), nullable=False),
        sa.Column("contract_status", sa.String(length=32), nullable=False),
        sa.Column("settlement_cycle", sa.String(length=32), nullable=False),
        sa.Column("risk_tier", sa.String(length=16), nullable=False),
        sa.Column("historical_violation_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("compliance_notes", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_code"),
        schema="public",
    )
    op.create_index("ix_clients_client_code", "clients", ["client_code"], schema="public")
    op.create_index("ix_clients_city_code", "clients", ["city_code"], schema="public")

    op.create_table(
        "sites",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("site_code", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.Column("city_code", sa.String(length=32), nullable=False),
        sa.Column("city_name", sa.String(length=64), nullable=False),
        sa.Column("district", sa.String(length=64), nullable=False),
        sa.Column("hourly_rate_cny", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("overtime_multiplier", sa.Numeric(precision=4, scale=2), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["public.clients.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("site_code"),
        schema="public",
    )
    op.create_index("ix_sites_site_code", "sites", ["site_code"], schema="public")
    op.create_index("ix_sites_client_id", "sites", ["client_id"], schema="public")
    op.create_index("ix_sites_city_code", "sites", ["city_code"], schema="public")

    op.create_table(
        "workers",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("worker_code", sa.String(length=64), nullable=False),
        sa.Column("primary_city_code", sa.String(length=32), nullable=False),
        sa.Column("primary_site_id", sa.String(length=64), nullable=True),
        sa.Column("real_name", sa.String(length=64), nullable=False),
        sa.Column("mobile_phone", sa.String(length=32), nullable=False),
        sa.Column("id_card_no", sa.String(length=32), nullable=False),
        sa.Column("bank_card_no", sa.String(length=32), nullable=False),
        sa.Column("bank_name", sa.String(length=64), nullable=False),
        sa.Column("home_address", sa.String(length=256), nullable=False),
        sa.Column("masked_name", sa.String(length=64), nullable=False),
        sa.Column("masked_phone", sa.String(length=32), nullable=False),
        sa.Column("masked_bank_card", sa.String(length=32), nullable=False),
        sa.Column("identity_match_key", sa.String(length=64), nullable=False),
        sa.Column("engagement_status", sa.String(length=32), nullable=False),
        sa.Column("bank_card_status", sa.String(length=32), nullable=False),
        sa.Column("onboarded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["primary_site_id"], ["public.sites.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("worker_code"),
        schema="public",
    )
    op.create_index("ix_workers_worker_code", "workers", ["worker_code"], schema="public")
    op.create_index(
        "ix_workers_primary_city_code", "workers", ["primary_city_code"], schema="public"
    )
    op.create_index(
        "ix_workers_identity_match_key", "workers", ["identity_match_key"], schema="public"
    )

    op.create_table(
        "settlement_batches",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("batch_code", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("total_amount_cny", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("worker_count", sa.Integer(), nullable=False),
        sa.Column("batch_status", sa.String(length=32), nullable=False),
        sa.Column("contract_no", sa.String(length=64), nullable=True),
        sa.Column("contract_signed", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("contract_entity_name", sa.String(length=128), nullable=True),
        sa.Column(
            "fulfillment_records_complete",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column("fulfillment_shift_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "fulfillment_verified_amount_cny",
            sa.Numeric(precision=12, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("payer_entity_name", sa.String(length=128), nullable=True),
        sa.Column("fund_flow_matched", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("invoice_entity_name", sa.String(length=128), nullable=True),
        sa.Column("invoice_category", sa.String(length=128), nullable=True),
        sa.Column("invoice_tax_id", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["public.clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_id"], ["public.sites.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("batch_code"),
        schema="public",
    )
    op.create_index(
        "ix_settlement_batches_batch_code", "settlement_batches", ["batch_code"], schema="public"
    )
    op.create_index(
        "ix_settlement_batches_client_id", "settlement_batches", ["client_id"], schema="public"
    )

    op.create_table(
        "shift_records",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("settlement_batch_id", sa.String(length=64), nullable=True),
        sa.Column("shift_date", sa.Date(), nullable=False),
        sa.Column("scheduled_start_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_end_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actual_clock_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("actual_clock_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_hours", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("approved_hours", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column(
            "overtime_hours",
            sa.Numeric(precision=5, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("attendance_status", sa.String(length=32), nullable=False),
        sa.Column("anomaly_reason", sa.String(length=256), nullable=True),
        sa.Column("hourly_rate_cny", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("rate_multiplier", sa.Numeric(precision=4, scale=2), nullable=False),
        sa.Column("overtime_multiplier", sa.Numeric(precision=4, scale=2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["worker_id"], ["public.workers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["public.clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_id"], ["public.sites.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["settlement_batch_id"], ["public.settlement_batches.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    op.create_index("ix_shift_records_worker_id", "shift_records", ["worker_id"], schema="public")
    op.create_index("ix_shift_records_client_id", "shift_records", ["client_id"], schema="public")
    op.create_index("ix_shift_records_site_id", "shift_records", ["site_id"], schema="public")
    op.create_index(
        "ix_shift_records_worker_date",
        "shift_records",
        ["worker_id", "shift_date"],
        schema="public",
    )

    op.create_table(
        "payout_items",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("worker_id", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("settlement_batch_id", sa.String(length=64), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("base_pay_cny", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column(
            "overtime_pay_cny",
            sa.Numeric(precision=10, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column("gross_amount_cny", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column(
            "deduction_amount_cny",
            sa.Numeric(precision=10, scale=2),
            nullable=False,
            server_default="0.00",
        ),
        sa.Column(
            "deduction_details",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("net_amount_cny", sa.Numeric(precision=10, scale=2), nullable=False),
        sa.Column("payout_status", sa.String(length=32), nullable=False),
        sa.Column("failure_reason_code", sa.String(length=64), nullable=True),
        sa.Column("failure_reason_detail", sa.String(length=256), nullable=True),
        sa.Column("masked_payout_receipt", sa.String(length=128), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["worker_id"], ["public.workers.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["client_id"], ["public.clients.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["site_id"], ["public.sites.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["settlement_batch_id"], ["public.settlement_batches.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
        schema="public",
    )
    op.create_index("ix_payout_items_worker_id", "payout_items", ["worker_id"], schema="public")
    op.create_index("ix_payout_items_client_id", "payout_items", ["client_id"], schema="public")
    op.create_index("ix_payout_items_site_id", "payout_items", ["site_id"], schema="public")
    op.create_index(
        "ix_payout_items_settlement_batch_id",
        "payout_items",
        ["settlement_batch_id"],
        schema="public",
    )
    op.create_index(
        "ix_payout_items_worker_period",
        "payout_items",
        ["worker_id", "period_start", "period_end"],
        schema="public",
    )

    op.create_table(
        "client_employee_directory",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("employee_ref_code", sa.String(length=64), nullable=False),
        sa.Column("identity_match_key", sa.String(length=64), nullable=False),
        sa.Column("masked_name", sa.String(length=64), nullable=False),
        sa.Column("employment_status", sa.String(length=32), nullable=False),
        sa.Column("department_tag", sa.String(length=64), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["client_id"], ["public.clients.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("client_id", "identity_match_key", name="uq_client_emp_dir_client_key"),
        schema="public",
    )
    op.create_index(
        "ix_client_employee_directory_client_id",
        "client_employee_directory",
        ["client_id"],
        schema="public",
    )
    op.create_index(
        "ix_client_employee_directory_identity_match_key",
        "client_employee_directory",
        ["identity_match_key"],
        schema="public",
    )


def downgrade() -> None:
    op.drop_table("client_employee_directory", schema="public")
    op.drop_table("payout_items", schema="public")
    op.drop_table("shift_records", schema="public")
    op.drop_table("settlement_batches", schema="public")
    op.drop_table("workers", schema="public")
    op.drop_table("sites", schema="public")
    op.drop_table("clients", schema="public")
