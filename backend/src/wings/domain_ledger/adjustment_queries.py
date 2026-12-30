"""只读台账查询工具共用的台账调整记录（LedgerAdjustment）批量加载与 DataScope 隔离辅助。"""

from __future__ import annotations

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.data_scope import build_data_scope_clause
from wings.domain_ledger.models import LedgerAdjustment
from wings.domain_ledger.tools import EvidenceIndexItem, VerifiedFactValue, dec_to_float
from wings.shared import DataScope, EvidenceSourceType

_ZERO = Decimal("0.00")


def serialize_adjustment(adj: LedgerAdjustment) -> dict[str, Any]:
    """将台账调整记录序列化为面向只读工具回显的稳定字典。"""
    return {
        "adjustment_id": adj.id,
        "target_entity_type": adj.target_entity_type,
        "target_entity_id": adj.target_entity_id,
        "settlement_batch_id": adj.settlement_batch_id,
        "adjustment_type": adj.adjustment_type,
        "delta_hours": dec_to_float(adj.delta_hours) if adj.delta_hours is not None else None,
        "delta_amount_cny": dec_to_float(adj.delta_amount_cny),
        "deduction_category": adj.deduction_category,
        "reason": adj.reason,
        "proposal_id": adj.proposal_id,
        "reversal_of_audit_event_id": adj.reversal_of_audit_event_id,
        "reversal_of_adjustment_id": adj.reversal_of_adjustment_id,
        "created_at": adj.created_at.isoformat(),
    }


def adjustment_to_evidence(adj: LedgerAdjustment) -> EvidenceIndexItem:
    """将台账调整记录转换为可供后置护栏核验的证据索引项。"""
    facts: dict[str, VerifiedFactValue] = {
        "target_entity_type": adj.target_entity_type,
        "target_entity_id": adj.target_entity_id,
        "adjustment_type": adj.adjustment_type,
        "delta_amount_cny": dec_to_float(adj.delta_amount_cny),
        "reason": adj.reason,
    }
    if adj.delta_hours is not None:
        facts["delta_hours"] = dec_to_float(adj.delta_hours)
    if adj.settlement_batch_id:
        facts["settlement_batch_id"] = adj.settlement_batch_id
    if adj.reversal_of_adjustment_id:
        facts["reversal_of_adjustment_id"] = adj.reversal_of_adjustment_id
    if adj.reversal_of_audit_event_id:
        facts["reversal_of_audit_event_id"] = adj.reversal_of_audit_event_id
    return EvidenceIndexItem(
        source_type=EvidenceSourceType.LEDGER_ADJUSTMENT,
        record_id=adj.id,
        verified_facts=facts,
    )


def summarize_adjustments(
    adjustments: Sequence[LedgerAdjustment],
) -> tuple[list[dict[str, Any]], Decimal, Decimal]:
    """返回序列化列表、累计工时差额与累计金额差额。"""
    delta_hours = sum(
        (adj.delta_hours for adj in adjustments if adj.delta_hours is not None), _ZERO
    )
    delta_amount = sum((adj.delta_amount_cny for adj in adjustments), _ZERO)
    return [serialize_adjustment(adj) for adj in adjustments], delta_hours, delta_amount


async def load_adjustments_by_targets(
    session: AsyncSession,
    *,
    target_entity_type: str,
    target_entity_ids: Sequence[str],
    data_scope: DataScope | None = None,
) -> dict[str, list[LedgerAdjustment]]:
    """按目标实体批量加载授权 DataScope 内的台账调整记录。"""
    ids = list(dict.fromkeys(i for i in target_entity_ids if i))
    if not ids:
        return {}
    stmt = (
        select(LedgerAdjustment)
        .where(
            LedgerAdjustment.target_entity_type == target_entity_type,
            LedgerAdjustment.target_entity_id.in_(ids),
        )
        .order_by(LedgerAdjustment.created_at.asc(), LedgerAdjustment.id.asc())
    )
    scope_clause = build_data_scope_clause(
        data_scope,
        client_col=LedgerAdjustment.client_id,
        site_col=LedgerAdjustment.site_id,
    )
    if scope_clause is not None:
        stmt = stmt.where(scope_clause)
    grouped: dict[str, list[LedgerAdjustment]] = {}
    for adj in (await session.execute(stmt)).scalars().all():
        grouped.setdefault(adj.target_entity_id, []).append(adj)
    return grouped


async def load_adjustments_by_workers(
    session: AsyncSession,
    *,
    worker_ids: Sequence[str],
    data_scope: DataScope | None = None,
) -> dict[str, list[LedgerAdjustment]]:
    """按零工批量加载授权 DataScope 内的台账调整记录。"""
    ids = list(dict.fromkeys(i for i in worker_ids if i))
    if not ids:
        return {}
    stmt = (
        select(LedgerAdjustment)
        .where(LedgerAdjustment.worker_id.in_(ids))
        .order_by(LedgerAdjustment.created_at.asc(), LedgerAdjustment.id.asc())
    )
    scope_clause = build_data_scope_clause(
        data_scope,
        client_col=LedgerAdjustment.client_id,
        site_col=LedgerAdjustment.site_id,
    )
    if scope_clause is not None:
        stmt = stmt.where(scope_clause)
    grouped: dict[str, list[LedgerAdjustment]] = {}
    for adj in (await session.execute(stmt)).scalars().all():
        grouped.setdefault(adj.worker_id, []).append(adj)
    return grouped


async def load_adjustments_for_batch(
    session: AsyncSession,
    *,
    batch_id: str,
    shift_ids: Sequence[str] = (),
    payout_ids: Sequence[str] = (),
    data_scope: DataScope | None = None,
) -> list[LedgerAdjustment]:
    """按批次 ID 及关联班次/明细加载授权 DataScope 内的台账调整记录（去重）。"""
    predicates: list[Any] = [LedgerAdjustment.settlement_batch_id == batch_id]
    if shift_ids:
        predicates.append(
            (LedgerAdjustment.target_entity_type == "ShiftRecord")
            & LedgerAdjustment.target_entity_id.in_(list(shift_ids))
        )
    if payout_ids:
        predicates.append(
            (LedgerAdjustment.target_entity_type == "PayoutItem")
            & LedgerAdjustment.target_entity_id.in_(list(payout_ids))
        )
    stmt = (
        select(LedgerAdjustment)
        .where(or_(*predicates))
        .order_by(LedgerAdjustment.created_at.asc(), LedgerAdjustment.id.asc())
    )
    scope_clause = build_data_scope_clause(
        data_scope,
        client_col=LedgerAdjustment.client_id,
        site_col=LedgerAdjustment.site_id,
    )
    if scope_clause is not None:
        stmt = stmt.where(scope_clause)
    return list((await session.execute(stmt)).scalars().all())
