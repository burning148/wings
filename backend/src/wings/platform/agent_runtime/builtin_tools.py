"""Built-in platform compliance-knowledge ToolSpecs (ADR-0009)."""

from __future__ import annotations

from typing import cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from wings.compliance_knowledge import ComplianceKnowledgeService
from wings.platform.agent_runtime.tool_registry import ToolRegistry, ToolSpec
from wings.platform.agent_runtime.types import (
    CallerTrustScope,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolSideEffect,
)
from wings.shared import AllowedEvidenceItem, EvidenceSourceType


class SearchComplianceRulesToolInput(BaseModel):
    """Unified input schema for `search_compliance_rules`."""

    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1)
    category: str | None = None
    city_code: str | None = None


async def _handle_search_compliance_rules(
    ctx: ToolExecutionContext,
    session: AsyncSession,
    args: BaseModel,
) -> ToolInvocationResult:
    del ctx
    parsed = cast(SearchComplianceRulesToolInput, args)
    service = ComplianceKnowledgeService(session)
    rule_result = await service.search_compliance_rules(
        parsed.query,
        category=parsed.category,
        city_code=parsed.city_code,
    )
    evidence_items = [
        AllowedEvidenceItem(
            source_type=EvidenceSourceType.COMPLIANCE_RULE,
            record_id=entry.record_id,
            verified_facts=dict(entry.verified_facts),
        )
        for entry in rule_result.evidence_index
    ]
    return ToolInvocationResult(
        ok=True,
        tool_name="search_compliance_rules",
        data=rule_result.model_dump(mode="json"),
        evidence_items=evidence_items,
        redacted=True,
    )


def register_compliance_knowledge_tools(registry: ToolRegistry) -> None:
    """Register versioned compliance rule search tool into a ToolRegistry."""
    registry.register(
        ToolSpec(
            name="search_compliance_rules",
            description=(
                "Search authoritative versioned ComplianceRules (national + SH/SZ) using "
                "structured filters and pg_trgm keyword matching."
            ),
            input_schema=SearchComplianceRulesToolInput,
            handler=_handle_search_compliance_rules,
            side_effect=ToolSideEffect.READ_ONLY,
            allowed_scopes=frozenset(
                {CallerTrustScope.SUBJECT_SCOPED, CallerTrustScope.INTERNAL_STAFF}
            ),
            tags=frozenset({"ticket", "compliance_review", "copilot", "copilot_free"}),
        )
    )
