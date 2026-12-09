"""3 pure read-only, client-bound tools mounted exclusively for ComplianceReview (ADR-0004).

Strictly enforces least privilege: NEVER mounts any C-side Worker query tool.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from wings.agent_workflow.ticket_tools import SearchComplianceRulesInput
from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.domain_ledger import (
    ClientBoundContext,
    ClientComplianceProfileInput,
    ClientLedgerTools,
    SettlementBatchAuditInput,
)
from wings.model_gateway import ToolDefinition
from wings.shared import AllowedEvidenceItem, EvidenceSourceType, PiiRedactor

COMPLIANCE_TOOL_DEFINITIONS: tuple[ToolDefinition, ...] = (
    ToolDefinition(
        name="get_settlement_batch_audit",
        description=(
            "Deterministically audit Four-Flow consistency (contract, fulfillment, fund, invoice) "
            "and active formal employee overlaps against ClientEmployeeDirectory for bound Client."
        ),
        parameters_schema=SettlementBatchAuditInput.model_json_schema(),
    ),
    ToolDefinition(
        name="get_client_compliance_profile",
        description=(
            "Query the bound Client's compliance profile, risk_tier, historical_violation_count, "
            "Sites, and recent SettlementBatch overview. Takes no arguments."
        ),
        parameters_schema=ClientComplianceProfileInput.model_json_schema(),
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

ALLOWED_COMPLIANCE_TOOL_NAMES: frozenset[str] = frozenset(
    t.name for t in COMPLIANCE_TOOL_DEFINITIONS
)


@dataclass(frozen=True)
class ComplianceToolExecutionOutcome:
    """Normalized redacted outcome returned after executing one read-only ComplianceReview tool."""

    tool_name: str
    content_json: str
    empty_reason: str | None
    evidence_items: list[AllowedEvidenceItem]
    four_flow_gaps: list[str]
    active_employee_overlap_count: int
    settlement_batch_audited: bool
    summary: str


class ComplianceReadOnlyToolExecutor:
    """Executes ONLY the 3 read-only ComplianceReview tools strictly bound to `client_id`."""

    def __init__(
        self,
        *,
        session: AsyncSession,
        client_id: str,
        as_of: datetime | None = None,
    ) -> None:
        self._ledger = ClientLedgerTools(
            session=session,
            context=ClientBoundContext(client_id=client_id, as_of=as_of or datetime.now(tz=UTC)),
        )
        self._knowledge = ComplianceKnowledgeService(session)
        self._redactor = PiiRedactor()

    async def execute(
        self, tool_name: str, arguments: dict[str, Any]
    ) -> ComplianceToolExecutionOutcome:
        """Validate arguments against strict schema (rejecting client_id & Worker tools)."""
        if tool_name not in ALLOWED_COMPLIANCE_TOOL_NAMES:
            err_payload = {
                "error": f"Tool '{tool_name}' is not permitted in ComplianceReview workflow"
            }
            return ComplianceToolExecutionOutcome(
                tool_name=tool_name,
                content_json=json.dumps(err_payload, ensure_ascii=False),
                empty_reason=None,
                evidence_items=[],
                four_flow_gaps=[],
                active_employee_overlap_count=0,
                settlement_batch_audited=False,
                summary=f"rejected unpermitted tool {tool_name}",
            )

        try:
            if tool_name == "get_settlement_batch_audit":
                parsed_audit = SettlementBatchAuditInput.model_validate(arguments)
                envelope = await self._ledger.get_settlement_batch_audit(
                    batch_id=parsed_audit.batch_id,
                )
                evidence_items = [
                    AllowedEvidenceItem(
                        source_type=item.source_type,
                        record_id=item.record_id,
                        verified_facts=dict(item.verified_facts),
                    )
                    for item in envelope.evidence_index
                ]
                raw_data: Any = envelope.data
                rows = cast(list[dict[str, Any]], raw_data) if isinstance(raw_data, list) else []
                gaps: list[str] = []
                overlap_count = 0
                for row in rows:
                    row_gaps = row.get("four_flow_gaps")
                    if isinstance(row_gaps, list):
                        for gap in cast(list[Any], row_gaps):
                            gap_str = str(gap)
                            if gap_str not in gaps:
                                gaps.append(gap_str)
                    overlap_count += int(row.get("active_employee_overlap_count", 0))

                dumped = envelope.model_dump(mode="json")
                return ComplianceToolExecutionOutcome(
                    tool_name=tool_name,
                    content_json=json.dumps(dumped, ensure_ascii=False),
                    empty_reason=envelope.empty_reason,
                    evidence_items=evidence_items,
                    four_flow_gaps=gaps,
                    active_employee_overlap_count=overlap_count,
                    settlement_batch_audited=len(rows) > 0,
                    summary=(
                        f"batches={len(rows)}, gaps={len(gaps)}, "
                        f"overlaps={overlap_count}, empty_reason={envelope.empty_reason}"
                    ),
                )

            if tool_name == "get_client_compliance_profile":
                ClientComplianceProfileInput.model_validate(arguments)
                envelope = await self._ledger.get_client_compliance_profile()
                evidence_items = [
                    AllowedEvidenceItem(
                        source_type=item.source_type,
                        record_id=item.record_id,
                        verified_facts=dict(item.verified_facts),
                    )
                    for item in envelope.evidence_index
                ]
                dumped = envelope.model_dump(mode="json")
                return ComplianceToolExecutionOutcome(
                    tool_name=tool_name,
                    content_json=json.dumps(dumped, ensure_ascii=False),
                    empty_reason=envelope.empty_reason,
                    evidence_items=evidence_items,
                    four_flow_gaps=[],
                    active_employee_overlap_count=0,
                    settlement_batch_audited=False,
                    summary=f"client_profile, empty_reason={envelope.empty_reason}",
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
            return ComplianceToolExecutionOutcome(
                tool_name=tool_name,
                content_json=json.dumps(dumped, ensure_ascii=False),
                empty_reason=rule_result.empty_reason,
                evidence_items=evidence_items,
                four_flow_gaps=[],
                active_employee_overlap_count=0,
                settlement_batch_audited=False,
                summary=f"rules={len(rule_result.data)}, empty_reason={rule_result.empty_reason}",
            )

        except ValidationError as exc:
            safe_err = self._redactor.redact_text(str(exc))
            return ComplianceToolExecutionOutcome(
                tool_name=tool_name,
                content_json=json.dumps(
                    {"error": "invalid_tool_arguments", "detail": safe_err},
                    ensure_ascii=False,
                ),
                empty_reason=None,
                evidence_items=[],
                four_flow_gaps=[],
                active_employee_overlap_count=0,
                settlement_batch_audited=False,
                summary=f"validation_error on {tool_name}",
            )
