"""Deterministic multi-turn Ticket context rehydration from PostgreSQL domain tables (ADR-0005).

Assembles a compact, strictly redacted context packet for Turns 2 and 3 directly from
authoritative PostgreSQL tables:
1. Prior redacted Worker `TicketMessage` turns (`domain_ledger.ticket_messages`).
2. Actual persisted `OutboundMessage` final texts (`delivery_and_audit.outbound_messages`),
   NEVER reading AI drafts from `DispositionPlan.proposed_reply` or prior LangGraph checkpoints.
3. Prior verified `EvidenceCitation` key-value ledger (`verification_status == 'verified'`)
   for BOTH prompt context and `intake_and_guard.evaluate_post_guardrail` whitelist reuse.

Zero LLM summarization, zero cross-turn checkpoint reuse, zero reversible PII map,
and zero cross-Ticket long-term memory.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.delivery_and_audit import OutboundMessageRecord
from wings.domain_ledger import DispositionPlan, TicketMessage
from wings.shared import (
    AllowedEvidenceItem,
    CitationFactValue,
    EvidenceCitation,
    EvidenceSourceType,
    EvidenceVerificationStatus,
    PiiRedactor,
)


class PriorOutboundRecord(BaseModel):
    """Formal persisted OutboundMessage sent on a prior turn (final human/AI truth)."""

    model_config = ConfigDict(extra="forbid")

    turn_no: int = Field(ge=1)
    origin: str
    content: str
    amended_from_message_id: str | None = None


def _empty_str_list() -> list[str]:
    return []


def _empty_outbound_list() -> list[PriorOutboundRecord]:
    return []


def _empty_turns() -> list[PriorTurnContext]:
    return []


def _empty_allowed_evidence() -> list[AllowedEvidenceItem]:
    return []


class PriorTurnContext(BaseModel):
    """Compact deterministic summary of one completed prior turn."""

    model_config = ConfigDict(extra="forbid")

    turn_no: int = Field(ge=1)
    worker_messages: list[str] = Field(default_factory=_empty_str_list)
    outbound_messages: list[PriorOutboundRecord] = Field(default_factory=_empty_outbound_list)


class RehydratedTicketContext(BaseModel):
    """Compact rehydrated multi-turn context packet assembled strictly from PostgreSQL."""

    model_config = ConfigDict(extra="forbid")

    ticket_id: str
    current_turn_no: int = Field(ge=1)
    prior_turns: list[PriorTurnContext] = Field(default_factory=_empty_turns)
    prior_verified_evidence: list[AllowedEvidenceItem] = Field(
        default_factory=_empty_allowed_evidence
    )


async def rehydrate_ticket_context(
    session: AsyncSession,
    *,
    ticket_id: str,
    current_turn_no: int,
    known_names: Sequence[str] = (),
    redactor: PiiRedactor | None = None,
) -> RehydratedTicketContext:
    """Deterministically rehydrate prior redacted turns & verified evidence from PostgreSQL."""
    if current_turn_no <= 1:
        return RehydratedTicketContext(ticket_id=ticket_id, current_turn_no=current_turn_no)

    pii = redactor or PiiRedactor()

    # 1. Prior redacted Worker messages (chronological)
    worker_msgs = (
        (
            await session.execute(
                select(TicketMessage)
                .where(
                    TicketMessage.ticket_id == ticket_id,
                    TicketMessage.role == "worker",
                    TicketMessage.turn_no < current_turn_no,
                )
                .order_by(
                    TicketMessage.turn_no.asc(),
                    TicketMessage.created_at.asc(),
                    TicketMessage.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )

    # 2. Prior formal OutboundMessage records (final truth, including Edit & Approve / Amend)
    outbound_rows = (
        (
            await session.execute(
                select(OutboundMessageRecord)
                .where(
                    OutboundMessageRecord.entity_type == "Ticket",
                    OutboundMessageRecord.entity_id == ticket_id,
                    OutboundMessageRecord.turn_no < current_turn_no,
                )
                .order_by(
                    OutboundMessageRecord.turn_no.asc(),
                    OutboundMessageRecord.created_at.asc(),
                    OutboundMessageRecord.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )

    # 3. Prior verified EvidenceCitation ledger from DispositionPlan (strictly verified only!)
    prior_plans = (
        (
            await session.execute(
                select(DispositionPlan)
                .where(
                    DispositionPlan.entity_type == "Ticket",
                    DispositionPlan.entity_id == ticket_id,
                    DispositionPlan.turn_no < current_turn_no,
                )
                .order_by(
                    DispositionPlan.turn_no.asc(),
                    DispositionPlan.created_at.asc(),
                    DispositionPlan.id.asc(),
                )
            )
        )
        .scalars()
        .all()
    )

    turns_map: dict[int, PriorTurnContext] = {}
    for msg in worker_msgs:
        bucket = turns_map.setdefault(msg.turn_no, PriorTurnContext(turn_no=msg.turn_no))
        bucket.worker_messages.append(
            pii.redact_text(msg.content_redacted, known_names=known_names)
        )

    for out in outbound_rows:
        bucket = turns_map.setdefault(out.turn_no, PriorTurnContext(turn_no=out.turn_no))
        bucket.outbound_messages.append(
            PriorOutboundRecord(
                turn_no=out.turn_no,
                origin=out.origin,
                content=pii.redact_text(out.content, known_names=known_names),
                amended_from_message_id=out.amended_from_message_id,
            )
        )

    prior_turns = [turns_map[tno] for tno in sorted(turns_map.keys())]

    # Merge verified citations deterministically by (source_type, record_id)
    merged_evidence: dict[tuple[EvidenceSourceType, str], dict[str, CitationFactValue]] = {}
    for plan in prior_plans:
        for raw_cit in plan.evidence_citations or []:
            try:
                citation = EvidenceCitation.model_validate(raw_cit)
            except Exception:
                continue
            if citation.verification_status != EvidenceVerificationStatus.VERIFIED:
                continue
            key = (citation.source_type, citation.record_id.strip())
            redacted_facts = cast(
                dict[str, Any],
                pii.redact_payload(dict(citation.verified_facts), known_names=known_names),
            )
            fact_bucket = merged_evidence.setdefault(key, {})
            for fk, fv in redacted_facts.items():
                if isinstance(fv, (str, int, float, bool)):
                    fact_bucket[fk] = fv

    prior_verified_evidence = [
        AllowedEvidenceItem(
            source_type=src_type,
            record_id=rec_id,
            verified_facts=facts,
        )
        for (src_type, rec_id), facts in merged_evidence.items()
    ]

    return RehydratedTicketContext(
        ticket_id=ticket_id,
        current_turn_no=current_turn_no,
        prior_turns=prior_turns,
        prior_verified_evidence=prior_verified_evidence,
    )


def render_rehydrated_context_block(ctx: RehydratedTicketContext) -> str:
    """Render a compact, strictly redacted prompt block for Turns 2 and 3."""
    if not ctx.prior_turns and not ctx.prior_verified_evidence:
        return ""

    lines: list[str] = [
        f'<rehydrated_prior_context ticket_id="{ctx.ticket_id}" '
        f'current_turn_no="{ctx.current_turn_no}">',
        (
            "以下为本工单前序轮次的确定性实表上下文（已脱敏，"
            "对外答复均以真实发出的 OutboundMessage 终稿为准）："
        ),
    ]
    for turn in ctx.prior_turns:
        lines.append(f"[Turn {turn.turn_no}]")
        for w_msg in turn.worker_messages:
            lines.append(f"- Worker: {w_msg}")
        for out_msg in turn.outbound_messages:
            amend_note = (
                f" (amends={out_msg.amended_from_message_id})"
                if out_msg.amended_from_message_id
                else ""
            )
            lines.append(
                f"- Official OutboundMessage [{out_msg.origin}{amend_note}]: {out_msg.content}"
            )

    if ctx.prior_verified_evidence:
        evidence_payload = [
            {
                "source_type": item.source_type.value,
                "record_id": item.record_id,
                "verified_facts": item.verified_facts,
            }
            for item in ctx.prior_verified_evidence
        ]
        lines.append(
            "prior_verified_evidence_whitelist: " + json.dumps(evidence_payload, ensure_ascii=False)
        )

    lines.append("</rehydrated_prior_context>")
    return "\n".join(lines)
