"""3+1 pure read-only, subject-bound tools mounted exclusively for the Ticket flow (ADR-0004)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.domain_ledger import (
    WorkerBoundContext,
    WorkerEngagementSummaryInput,
    WorkerLedgerTools,
    WorkerPayoutBreakdownInput,
    WorkerShiftAttendanceInput,
)
from wings.model_gateway import ToolDefinition
from wings.shared import AllowedEvidenceItem, EvidenceSourceType, PiiRedactor


class SearchComplianceRulesInput(BaseModel):
    """LLM-facing parameter schema for `search_compliance_rules` (no subject identifiers)."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    category: str | None = None
    city_code: str | None = None


TICKET_TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="get_worker_shift_attendance",
        description=(
            "Query the bound Worker's ShiftRecords (scheduled/approved/overtime hours, "
            "clock-in/out, attendance_status, hourly_rate_cny) within [date_from, date_to]."
        ),
        parameters_schema=WorkerShiftAttendanceInput.model_json_schema(),
    ),
    ToolDefinition(
        name="get_worker_payout_breakdown",
        description=(
            "Query the bound Worker's PayoutItems (base_pay, overtime_pay, deduction_details, "
            "net_amount_cny, payout_status, failure_reason_code) overlapping [date_from, date_to]."
        ),
        parameters_schema=WorkerPayoutBreakdownInput.model_json_schema(),
    ),
    ToolDefinition(
        name="get_worker_engagement_summary",
        description=(
            "Query the bound Worker's masked engagement summary, bank_card_status, "
            "primary_site, and shift/payout aggregates. Takes no arguments."
        ),
        parameters_schema=WorkerEngagementSummaryInput.model_json_schema(),
    ),
    ToolDefinition(
        name="search_compliance_rules",
        description=(
            "Search authoritative versioned ComplianceRules (national + SH/SZ) using "
            "structured filters and pg_trgm keyword matching."
        ),
        parameters_schema=SearchComplianceRulesInput.model_json_schema(),
    ),
)

ALLOWED_TICKET_TOOL_NAMES: frozenset[str] = frozenset(t.name for t in TICKET_TOOL_DEFINITIONS)


@dataclass(frozen=True)
class ToolExecutionOutcome:
    """Normalized redacted outcome returned after executing one read-only Ticket tool."""

    tool_name: str
    content_json: str
    empty_reason: str | None
    evidence_items: list[AllowedEvidenceItem]
    has_ledger_discrepancy: bool
    has_unlawful_deduction: bool
    shift_overtime_hours_detected: bool
    payout_zero_overtime_pay_detected: bool
    summary: str


class TicketReadOnlyToolExecutor:
    """Executes ONLY the 3+1 read-only Ticket tools strictly bound to `worker_id`."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        worker_id: str,
        as_of: datetime | None = None,
    ) -> None:
        self._ledger = WorkerLedgerTools(
            session=session,
            context=WorkerBoundContext(worker_id=worker_id, as_of=as_of or datetime.now(tz=UTC)),
        )
        self._knowledge = ComplianceKnowledgeService(session)
        self._redactor = PiiRedactor()

    async def execute(self, tool_name: str, arguments: dict[str, Any]) -> ToolExecutionOutcome:
        """Validate arguments against strict schema (rejecting worker_id) and run read-only tool."""
        if tool_name not in ALLOWED_TICKET_TOOL_NAMES:
            err_payload = {"error": f"Tool '{tool_name}' is not permitted in Ticket workflow"}
            return ToolExecutionOutcome(
                tool_name=tool_name,
                content_json=json.dumps(err_payload, ensure_ascii=False),
                empty_reason=None,
                evidence_items=[],
                has_ledger_discrepancy=False,
                has_unlawful_deduction=False,
                shift_overtime_hours_detected=False,
                payout_zero_overtime_pay_detected=False,
                summary=f"rejected unknown tool {tool_name}",
            )

        try:
            if tool_name == "get_worker_shift_attendance":
                parsed_shift = WorkerShiftAttendanceInput.model_validate(arguments)
                envelope = await self._ledger.get_worker_shift_attendance(
                    date_from=parsed_shift.date_from,
                    date_to=parsed_shift.date_to,
                    site_id=parsed_shift.site_id,
                )
                evidence_items = [
                    AllowedEvidenceItem(
                        source_type=item.source_type,
                        record_id=item.record_id,
                        verified_facts=dict(item.verified_facts),
                    )
                    for item in envelope.evidence_index
                ]
                raw_shift_data: Any = envelope.data
                rows = (
                    cast(list[dict[str, Any]], raw_shift_data)
                    if isinstance(raw_shift_data, list)
                    else []
                )
                has_anomaly = any(
                    str(r.get("attendance_status", "normal")) != "normal" for r in rows
                )
                has_ot = any(float(r.get("overtime_hours", 0.0)) > 0.0 for r in rows)
                dumped = envelope.model_dump(mode="json")
                return ToolExecutionOutcome(
                    tool_name=tool_name,
                    content_json=json.dumps(dumped, ensure_ascii=False),
                    empty_reason=envelope.empty_reason,
                    evidence_items=evidence_items,
                    has_ledger_discrepancy=has_anomaly,
                    has_unlawful_deduction=False,
                    shift_overtime_hours_detected=has_ot,
                    payout_zero_overtime_pay_detected=False,
                    summary=f"shifts={len(rows)}, empty_reason={envelope.empty_reason}",
                )

            if tool_name == "get_worker_payout_breakdown":
                parsed_payout = WorkerPayoutBreakdownInput.model_validate(arguments)
                envelope = await self._ledger.get_worker_payout_breakdown(
                    date_from=parsed_payout.date_from,
                    date_to=parsed_payout.date_to,
                    payout_status=parsed_payout.payout_status,
                )
                evidence_items = [
                    AllowedEvidenceItem(
                        source_type=item.source_type,
                        record_id=item.record_id,
                        verified_facts=dict(item.verified_facts),
                    )
                    for item in envelope.evidence_index
                ]
                raw_shift_data: Any = envelope.data
                rows = (
                    cast(list[dict[str, Any]], raw_shift_data)
                    if isinstance(raw_shift_data, list)
                    else []
                )
                has_unlawful = any(bool(r.get("has_unlawful_deduction", False)) for r in rows)
                zero_ot_pay = any(float(r.get("overtime_pay_cny", 0.0)) == 0.0 for r in rows)
                dumped = envelope.model_dump(mode="json")
                return ToolExecutionOutcome(
                    tool_name=tool_name,
                    content_json=json.dumps(dumped, ensure_ascii=False),
                    empty_reason=envelope.empty_reason,
                    evidence_items=evidence_items,
                    has_ledger_discrepancy=has_unlawful,
                    has_unlawful_deduction=has_unlawful,
                    shift_overtime_hours_detected=False,
                    payout_zero_overtime_pay_detected=zero_ot_pay,
                    summary=f"payouts={len(rows)}, empty_reason={envelope.empty_reason}",
                )

            if tool_name == "get_worker_engagement_summary":
                WorkerEngagementSummaryInput.model_validate(arguments)
                envelope = await self._ledger.get_worker_engagement_summary()
                evidence_items = [
                    AllowedEvidenceItem(
                        source_type=item.source_type,
                        record_id=item.record_id,
                        verified_facts=dict(item.verified_facts),
                    )
                    for item in envelope.evidence_index
                ]
                dumped = envelope.model_dump(mode="json")
                return ToolExecutionOutcome(
                    tool_name=tool_name,
                    content_json=json.dumps(dumped, ensure_ascii=False),
                    empty_reason=envelope.empty_reason,
                    evidence_items=evidence_items,
                    has_ledger_discrepancy=False,
                    has_unlawful_deduction=False,
                    shift_overtime_hours_detected=False,
                    payout_zero_overtime_pay_detected=False,
                    summary=f"engagement_summary, empty_reason={envelope.empty_reason}",
                )

            # search_compliance_rules
            parsed_search = SearchComplianceRulesInput.model_validate(arguments)
            rule_result = await self._knowledge.search_compliance_rules(
                parsed_search.query,
                category=parsed_search.category,
                city_code=parsed_search.city_code,
            )
            evidence_items = [
                AllowedEvidenceItem(
                    source_type=EvidenceSourceType.COMPLIANCE_RULE,
                    record_id=entry.record_id,
                    verified_facts=dict(entry.verified_facts),
                )
                for entry in rule_result.evidence_index
            ]
            dumped = rule_result.model_dump(mode="json")
            return ToolExecutionOutcome(
                tool_name=tool_name,
                content_json=json.dumps(dumped, ensure_ascii=False),
                empty_reason=rule_result.empty_reason,
                evidence_items=evidence_items,
                has_ledger_discrepancy=False,
                has_unlawful_deduction=False,
                shift_overtime_hours_detected=False,
                payout_zero_overtime_pay_detected=False,
                summary=f"rules={len(rule_result.data)}, empty_reason={rule_result.empty_reason}",
            )

        except ValidationError as exc:
            safe_err = self._redactor.redact_text(str(exc))
            return ToolExecutionOutcome(
                tool_name=tool_name,
                content_json=json.dumps(
                    {"error": "invalid_tool_arguments", "detail": safe_err}, ensure_ascii=False
                ),
                empty_reason=None,
                evidence_items=[],
                has_ledger_discrepancy=False,
                has_unlawful_deduction=False,
                shift_overtime_hours_detected=False,
                payout_zero_overtime_pay_detected=False,
                summary=f"validation_error on {tool_name}",
            )
