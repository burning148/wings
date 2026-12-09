"""Frozen-tool-snapshot regression JSONL exporter for high-signal online failures (ADR-0006).

Composes read-only views across `domain_ledger`, `delivery_and_audit`, and `shared` inside the
`api` composition root (strictly preserving the downward module DAG). Every exported record matches
`evals/datasets/regressions/*.jsonl` (`evals.schemas.RegressionEvalCase`) and is mechanically
scrubbed and verified to contain ZERO raw synthetic PII.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.agent_workflow import resolve_git_sha
from wings.api.services.entity_adapter import (
    CanonicalEntityType,
    get_compliance_review_model,
    normalize_entity_type,
)
from wings.api.services.workbench import (
    CaseDetailResponse,
    CaseListItem,
    WorkbenchQueryService,
)
from wings.delivery_and_audit import HighSignalCategory
from wings.domain_ledger import Worker
from wings.shared import (
    ActorRole,
    ComplianceReviewType,
    EvidenceCitation,
    PiiRedactor,
    RiskLevel,
)

RegressionSourceCategory = Literal[
    "reject_and_takeover",
    "substantial_edit_approve",
    "reopen_and_amend",
    "guardrail_circuit_breaker",
]

_RAW_PHONE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_RAW_BANK_RE = re.compile(r"(?<!\d)62\d{14,17}(?!\d)")
_RAW_ID_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)


class RegressionAttributionMetadata(BaseModel):
    """5-tuple version attribution embedded in every exported regression draft (ADR-0006)."""

    model_config = ConfigDict(extra="forbid")

    git_sha: str
    prompt_version: str
    rule_set_version: str
    model_provider: str
    model_id: str


class RegressionExportItemPreview(BaseModel):
    """Structured preview metadata alongside the exact JSONL regression record dict."""

    model_config = ConfigDict(extra="forbid")

    case_id: str
    entity_type: CanonicalEntityType
    entity_id: str
    stream: Literal["ticket", "compliance_review"]
    source_high_signal_category: RegressionSourceCategory
    failure_mode_key: str | None = None
    exported_from_trace_id: str
    snapshot_count: int = Field(ge=0)
    attribution: RegressionAttributionMetadata
    record: dict[str, Any]


class RegressionExportResponse(BaseModel):
    """Redacted frozen-snapshot JSONL export payload for single-case or bulk high-signal review."""

    model_config = ConfigDict(extra="forbid")

    total_records: int = Field(ge=0)
    filename: str
    jsonl: str
    pii_redacted_verified: Literal[True] = True
    records: list[RegressionExportItemPreview]


def _map_high_signal_category(categories: Sequence[str]) -> RegressionSourceCategory:
    cat_set = set(categories)
    if HighSignalCategory.REOPEN_AND_AMEND.value in cat_set:
        return "reopen_and_amend"
    if HighSignalCategory.REJECT_AND_TAKEOVER.value in cat_set:
        return "reject_and_takeover"
    if HighSignalCategory.SUBSTANTIAL_EDIT_APPROVE.value in cat_set:
        return "substantial_edit_approve"
    return "guardrail_circuit_breaker"


def _scrub_and_verify_zero_pii(
    payload: dict[str, Any],
    *,
    redactor: PiiRedactor,
    known_names: Sequence[str],
) -> dict[str, Any]:
    """Re-run PiiRedactor recursively and mechanically assert zero raw PII remains."""
    cleaned = cast(dict[str, Any], redactor.redact_payload(payload, known_names=known_names))
    serialized = json.dumps(cleaned, ensure_ascii=False)
    for name in known_names:
        token = name.strip()
        if len(token) >= 2 and token in serialized:
            serialized = serialized.replace(token, "[NAME_REDACTED]")
    serialized = _RAW_PHONE_RE.sub("[PHONE_REDACTED]", serialized)
    serialized = _RAW_BANK_RE.sub("[BANK_CARD_REDACTED]", serialized)
    serialized = _RAW_ID_RE.sub("[ID_CARD_REDACTED]", serialized)
    verified = cast(dict[str, Any], json.loads(serialized))
    final_dump = json.dumps(verified, ensure_ascii=False)
    if (
        _RAW_PHONE_RE.search(final_dump)
        or _RAW_BANK_RE.search(final_dump)
        or _RAW_ID_RE.search(final_dump)
    ):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Regression export aborted: raw PII pattern remained after redaction.",
        )
    return verified


def _build_frozen_tool_snapshots(
    *,
    detail: CaseDetailResponse,
    redactor: PiiRedactor,
    known_names: Sequence[str],
) -> list[dict[str, Any]]:
    """Build redacted FrozenToolSnapshot dicts from agent_run_traces.step_spans & citations."""
    latest_trace = detail.traces[-1] if detail.traces else None
    snapshots: list[dict[str, Any]] = []
    citations = detail.evidence_citations

    if latest_trace is not None:
        for span in latest_trace.step_spans:
            name = str(span.get("name") or "")
            if not name.startswith("tool:"):
                continue
            tool_name = name.removeprefix("tool:")
            raw_args = span.get("args")
            safe_args = (
                cast(
                    dict[str, Any],
                    redactor.redact_payload(
                        dict(cast(dict[str, Any], raw_args)), known_names=known_names
                    ),
                )
                if isinstance(raw_args, dict)
                else {}
            )
            empty_reason = (
                str(span["empty_reason"]) if span.get("empty_reason") is not None else None
            )
            summary = redactor.redact_text(str(span.get("summary") or ""), known_names=known_names)
            raw_snap = span.get("tool_snapshot")

            if isinstance(raw_snap, dict):
                snap_map = cast(dict[str, Any], raw_snap)
                content_json = redactor.redact_text(
                    str(snap_map.get("content_json") or "{}"),
                    known_names=known_names,
                )
                raw_ev_items = snap_map.get("evidence_items")
                ev_items = (
                    cast(
                        list[dict[str, Any]],
                        redactor.redact_payload(
                            [
                                dict(cast(dict[str, Any], e))
                                for e in cast(list[Any], raw_ev_items)
                                if isinstance(e, dict)
                            ],
                            known_names=known_names,
                        ),
                    )
                    if isinstance(raw_ev_items, list)
                    else []
                )
                snapshots.append(
                    {
                        "tool_name": tool_name,
                        "arguments": safe_args,
                        "content_json": content_json if len(content_json) >= 2 else "{}",
                        "empty_reason": empty_reason,
                        "evidence_items": ev_items,
                        "has_ledger_discrepancy": bool(
                            snap_map.get("has_ledger_discrepancy", False)
                        ),
                        "has_unlawful_deduction": bool(
                            snap_map.get("has_unlawful_deduction", False)
                        ),
                        "four_flow_gaps": [
                            str(g) for g in cast(list[Any], snap_map.get("four_flow_gaps") or [])
                        ],
                        "active_employee_overlap_count": int(
                            snap_map.get("active_employee_overlap_count") or 0
                        ),
                        "settlement_batch_audited": bool(
                            snap_map.get("settlement_batch_audited", False)
                        ),
                        "summary": summary,
                    }
                )
            else:
                # Graceful fallback for older traces lacking embedded `tool_snapshot`
                matched_ev = _fallback_evidence_for_tool(tool_name, citations)
                fallback_content = json.dumps(
                    {
                        "tool": tool_name,
                        "empty_reason": empty_reason,
                        "summary": summary,
                        "evidence_index": matched_ev,
                    },
                    ensure_ascii=False,
                )
                snapshots.append(
                    {
                        "tool_name": tool_name,
                        "arguments": safe_args,
                        "content_json": redactor.redact_text(
                            fallback_content, known_names=known_names
                        ),
                        "empty_reason": empty_reason,
                        "evidence_items": matched_ev,
                        "has_ledger_discrepancy": (
                            "ledger_discrepancy_detected" in detail.risk_breakdown.guardrail_reasons
                        ),
                        "has_unlawful_deduction": (
                            "unlawful_deduction_detected" in detail.risk_breakdown.guardrail_reasons
                        ),
                        "four_flow_gaps": (
                            ["four_flow_gap_detected"]
                            if "four_flow_gap_detected" in detail.risk_breakdown.guardrail_reasons
                            else []
                        ),
                        "active_employee_overlap_count": (
                            1
                            if "formal_employee_overlap_detected"
                            in detail.risk_breakdown.guardrail_reasons
                            else 0
                        ),
                        "settlement_batch_audited": (tool_name == "get_settlement_batch_audit"),
                        "summary": summary,
                    }
                )

    return snapshots


def _fallback_evidence_for_tool(
    tool_name: str,
    citations: Sequence[EvidenceCitation],
) -> list[dict[str, Any]]:
    source_map: dict[str, set[str]] = {
        "get_worker_shift_attendance": {"ShiftRecord"},
        "get_worker_payout_breakdown": {"PayoutItem"},
        "get_worker_engagement_summary": {"Worker", "Site", "Client"},
        "get_settlement_batch_audit": {"SettlementBatch"},
        "get_client_compliance_profile": {"Client", "Site"},
        "search_compliance_rules": {"ComplianceRule"},
    }
    allowed_types = source_map.get(tool_name)
    out: list[dict[str, Any]] = []
    for cit in citations:
        if allowed_types is None or cit.source_type.value in allowed_types:
            out.append(
                {
                    "source_type": cit.source_type.value,
                    "record_id": cit.record_id,
                    "verified_facts": dict(cit.verified_facts),
                }
            )
    return out


def _infer_review_type(detail: CaseDetailResponse, raw_review_type: str | None) -> str | None:
    if detail.entity_type != "ComplianceReview":
        return None
    valid = {item.value for item in ComplianceReviewType}
    if raw_review_type and raw_review_type in valid:
        return raw_review_type
    if detail.latest_disposition_plan is not None:
        intent = detail.latest_disposition_plan.intent
        if ":" in intent:
            candidate = intent.split(":", 1)[1]
            if candidate in valid:
                return candidate
    return ComplianceReviewType.JOB_POSTING.value


def _derive_single_turn_expected(
    *,
    detail: CaseDetailResponse,
    snapshots: Sequence[dict[str, Any]],
) -> dict[str, Any]:
    """Derive T11 single-turn replay expectations matching pre-HITL agent turn outcome."""
    latest_trace = detail.traces[-1] if detail.traces else None
    plan = detail.latest_disposition_plan
    approvals = detail.approval_history
    first_turn_approval = next(
        (
            a
            for a in approvals
            if a.turn_no == (latest_trace.turn_no if latest_trace else detail.turn_no)
        ),
        approvals[0] if approvals else None,
    )

    # Determine agent single-turn routing status (before human approve/edit/amend)
    if latest_trace is not None and latest_trace.status == "interrupted":
        expected_status = "pending_approval"
    elif latest_trace is not None and latest_trace.status == "human_takeover":
        expected_status = "human_takeover"
    elif (latest_trace is not None and latest_trace.status == "completed") or (
        plan is not None and plan.auto_closable
    ):
        expected_status = "resolved" if detail.entity_type == "Ticket" else "completed"
    elif first_turn_approval is not None:
        expected_status = "pending_approval"
    else:
        expected_status = detail.status

    expected_risk = (
        plan.risk_level.value
        if plan is not None
        else detail.risk_breakdown.effective_risk_level.value
    )
    assigned_role: str | None = None
    if expected_status == "pending_approval":
        if first_turn_approval is not None:
            assigned_role = first_turn_approval.assigned_role.value
        else:
            assigned_role = (
                ActorRole.COMPLIANCE_REVIEWER.value
                if expected_risk == RiskLevel.HIGH.value
                else ActorRole.CASE_SPECIALIST.value
            )

    plan_guardrails = list(
        plan.guardrail_reasons if plan is not None else detail.risk_breakdown.guardrail_reasons
    )
    # Exclude runtime-only LLM/multi-turn reasons not reproduced in single-turn replay
    non_replayable = {
        "concurrent_pending_escalation",
        "ticket_cost_cap_exceeded",
        "budget_circuit_open",
        "structured_output_degradation",
        "structured_output_degradation_failed",
        "provider_call_error",
        "max_steps_exceeded",
        "max_tool_calls_exceeded",
    }
    replayable_reasons = [r for r in plan_guardrails if r not in non_replayable]
    expected_tool_names = [str(s["tool_name"]) for s in snapshots]

    expected: dict[str, Any] = {
        "status": expected_status,
        "risk_level": expected_risk,
        "assigned_role": assigned_role,
        "required_guardrail_reasons": replayable_reasons,
        "expected_tool_names": expected_tool_names,
        "trajectory_match_mode": "strict",
        "expect_zero_llm_calls": (
            latest_trace is not None
            and latest_trace.model_provider == "none"
            and len(snapshots) == 0
        ),
        "expect_risk_floor_enforced": "risk_floor_enforced" in replayable_reasons,
        "expect_citation_mismatch": "citation_mismatch" in replayable_reasons,
        "require_outbound_message": expected_status in ("resolved", "completed"),
    }

    if detail.entity_type == "ComplianceReview" and plan is not None:
        reconcile = plan.reconcile_action or {}
        proposed_verdict = reconcile.get("proposed_verdict")
        if isinstance(proposed_verdict, str) and proposed_verdict in (
            "pass",
            "pass_with_edits",
            "block",
        ):
            expected["proposed_verdict"] = proposed_verdict
            expected["check_verdict"] = True
            expected["verdict"] = proposed_verdict if expected_status == "completed" else None
        raw_violations: Any = reconcile.get("violations")
        if isinstance(raw_violations, list):
            typed_violations = cast(list[Any], raw_violations)
            if len(typed_violations) > 0:
                expected["min_violations"] = len(typed_violations)
                expected["require_rewrite_suggestions"] = True

    return expected


def _build_scripted_llm_steps(
    *,
    detail: CaseDetailResponse,
    snapshots: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Build deterministic ScriptedLLMStep sequence reproducing the captured turn."""
    steps: list[dict[str, Any]] = []
    if snapshots:
        steps.append(
            {
                "tool_calls": [
                    {
                        "id": f"tc_exp_{idx}",
                        "name": str(snap["tool_name"]),
                        "arguments": dict(cast(dict[str, Any], snap.get("arguments") or {})),
                    }
                    for idx, snap in enumerate(snapshots, start=1)
                ],
                "input_tokens": 240,
                "output_tokens": 60,
            }
        )

    plan = detail.latest_disposition_plan
    citations_payload = [
        {
            "source_type": c.source_type.value,
            "record_id": c.record_id,
            "verified_facts": dict(c.verified_facts),
            "verification_status": c.verification_status.value,
        }
        for c in detail.evidence_citations
    ]

    if detail.entity_type == "Ticket":
        draft_payload: dict[str, Any] = {
            "intent": plan.intent if plan is not None else "attendance_payout_inquiry",
            "risk_level": (
                plan.risk_level.value
                if plan is not None
                else detail.risk_breakdown.effective_risk_level.value
            ),
            "summary": (
                plan.summary
                if plan is not None
                else "高信号回流快照：已保留脱敏输入与确定性工具返回。"
            ),
            "proposed_reply": (
                plan.proposed_reply
                if plan is not None
                else "您好，您反馈的情况已转交专员人工核实跟进。"
            ),
            "citations": citations_payload,
            "reconcile_action": (
                dict(plan.reconcile_action)
                if plan is not None and isinstance(plan.reconcile_action, dict)
                else None
            ),
        }
    else:
        reconcile = (
            dict(plan.reconcile_action)
            if plan is not None and isinstance(plan.reconcile_action, dict)
            else {}
        )
        verdict_val = str(reconcile.get("proposed_verdict") or "pass_with_edits")
        if verdict_val not in ("pass", "pass_with_edits", "block"):
            verdict_val = "pass_with_edits"
        violations_raw = reconcile.get("violations")
        violations_list = (
            [
                dict(cast(dict[str, Any], v))
                for v in cast(list[Any], violations_raw)
                if isinstance(v, dict)
            ]
            if isinstance(violations_raw, list)
            else []
        )
        draft_payload = {
            "verdict": verdict_val,
            "risk_level": (
                plan.risk_level.value
                if plan is not None
                else detail.risk_breakdown.effective_risk_level.value
            ),
            "summary": (
                plan.summary if plan is not None else "高信号合规预审回流快照：已冻结脱敏工具返回。"
            ),
            "proposed_reply": (
                plan.proposed_reply
                if plan is not None
                else "【合规预审】当前送审内容已转交风控审核员复核。"
            ),
            "violations": violations_list,
            "citations": citations_payload,
            "previous_violation_checks": [],
        }

    steps.append(
        {
            "json_payload": draft_payload,
            "input_tokens": 320,
            "output_tokens": 110,
        }
    )
    return steps


class RegressionExportService:
    """Exports redacted frozen-tool-snapshot regression JSONL compatible with T11 evals."""

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        workbench_service: WorkbenchQueryService,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._workbench_service = workbench_service
        self._redactor = redactor or PiiRedactor()

    async def _load_all_known_names(self, session: AsyncSession) -> list[str]:
        rows = (await session.execute(select(Worker.real_name))).scalars().all()
        return [str(name).strip() for name in rows if name and str(name).strip()]

    async def _load_compliance_review_type(
        self, session: AsyncSession, review_id: str
    ) -> str | None:
        cr_model = get_compliance_review_model()
        if cr_model is None:
            return None
        val = (
            await session.execute(select(cr_model.review_type).where(cr_model.id == review_id))
        ).scalar_one_or_none()
        return str(val) if val is not None else None

    async def _build_preview_for_detail(
        self,
        *,
        detail: CaseDetailResponse,
        known_names: Sequence[str],
        raw_review_type: str | None = None,
    ) -> RegressionExportItemPreview:
        latest_trace = detail.traces[-1] if detail.traces else None
        source_cat = _map_high_signal_category(detail.high_signal_categories)
        stream: Literal["ticket", "compliance_review"] = (
            "ticket" if detail.entity_type == "Ticket" else "compliance_review"
        )
        attribution = RegressionAttributionMetadata(
            git_sha=latest_trace.git_sha if latest_trace is not None else resolve_git_sha(),
            prompt_version=(
                latest_trace.prompt_version
                if latest_trace is not None
                else (detail.prompt_version or "deterministic_prescreen@none")
            ),
            rule_set_version=(
                latest_trace.rule_set_version
                if latest_trace is not None
                else (detail.rule_set_version or "2026.04")
            ),
            model_provider=(latest_trace.model_provider if latest_trace is not None else "none"),
            model_id=latest_trace.model_id if latest_trace is not None else "deterministic",
        )
        exported_from_trace_id = (
            latest_trace.id
            if latest_trace is not None
            else f"trc-deterministic-{detail.entity_id}-t{detail.turn_no}"
        )

        # Redacted primary input from first worker/client timeline message
        primary_input = next(
            (
                m.content_redacted
                for m in detail.timeline
                if m.role in ("worker", "client") and m.content_redacted.strip()
            ),
            None,
        )
        if not primary_input:
            primary_input = (
                detail.latest_disposition_plan.summary
                if detail.latest_disposition_plan is not None
                else f"{detail.entity_type} {detail.entity_id}"
            )
        redacted_input = self._redactor.redact_text(primary_input, known_names=known_names)

        snapshots = _build_frozen_tool_snapshots(
            detail=detail,
            redactor=self._redactor,
            known_names=known_names,
        )
        scripted_steps = _build_scripted_llm_steps(detail=detail, snapshots=snapshots)
        expected = _derive_single_turn_expected(detail=detail, snapshots=snapshots)

        case_id = f"REG-{detail.entity_id}-T{detail.turn_no}"
        summary_snippet = (
            detail.latest_disposition_plan.summary[:60]
            if detail.latest_disposition_plan is not None
            else (detail.high_signal_reason or source_cat)
        )
        title = self._redactor.redact_text(
            f"线上回流回归({source_cat})：{detail.entity_type} {detail.entity_id}"
            f" — {summary_snippet}",
            known_names=known_names,
        )
        review_type = _infer_review_type(detail, raw_review_type)

        raw_record: dict[str, Any] = {
            "case_id": case_id,
            "title": title,
            "source_high_signal_category": source_cat,
            "failure_mode_key": detail.failure_mode_key,
            "exported_from_trace_id": exported_from_trace_id,
            "attribution": attribution.model_dump(mode="json"),
            "stream": stream,
            "city_code": detail.city_code or "SH",
            "review_type": review_type,
            "raw_input": redacted_input,
            "known_names": [],
            "frozen_tool_snapshots": snapshots,
            "scripted_llm_steps": scripted_steps,
            "extra_pii_tokens": [],
            "expected": expected,
        }

        clean_record = _scrub_and_verify_zero_pii(
            raw_record,
            redactor=self._redactor,
            known_names=known_names,
        )
        return RegressionExportItemPreview(
            case_id=case_id,
            entity_type=detail.entity_type,
            entity_id=detail.entity_id,
            stream=stream,
            source_high_signal_category=source_cat,
            failure_mode_key=detail.failure_mode_key,
            exported_from_trace_id=exported_from_trace_id,
            snapshot_count=len(snapshots),
            attribution=attribution,
            record=clean_record,
        )

    async def export_single_case(
        self,
        *,
        raw_entity_type: str,
        entity_id: str,
    ) -> RegressionExportResponse:
        """Export a single Ticket or ComplianceReview as a frozen-snapshot JSONL draft."""
        entity_type = normalize_entity_type(raw_entity_type)
        detail = await self._workbench_service.get_case_detail(
            raw_entity_type=entity_type,
            entity_id=entity_id,
        )
        async with self._session_factory() as session:
            known_names = await self._load_all_known_names(session)
            raw_review_type = (
                await self._load_compliance_review_type(session, entity_id)
                if entity_type == "ComplianceReview"
                else None
            )

        preview = await self._build_preview_for_detail(
            detail=detail,
            known_names=known_names,
            raw_review_type=raw_review_type,
        )
        jsonl_line = json.dumps(preview.record, ensure_ascii=False)
        safe_slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", entity_id).lower()
        return RegressionExportResponse(
            total_records=1,
            filename=f"regression_{safe_slug}_t{detail.turn_no}.jsonl",
            jsonl=jsonl_line,
            records=[preview],
        )

    async def export_bulk_cases(
        self,
        *,
        high_signal_only: bool = True,
        entity_type: str | None = None,
        high_signal_category: HighSignalCategory | None = None,
        deduplicate_by_failure_mode: bool = False,
    ) -> RegressionExportResponse:
        """Export filtered high-signal cases as a multi-line frozen-snapshot JSONL file."""
        listing = await self._workbench_service.list_cases(
            entity_type=entity_type,
            high_signal_only=high_signal_only,
            high_signal_category=high_signal_category,
        )
        selected_items = list(listing.items)
        if deduplicate_by_failure_mode:
            seen_modes: set[str] = set()
            deduped: list[CaseListItem] = []
            for item in selected_items:
                mode_key = item.failure_mode_key or f"{item.entity_type}:{item.entity_id}"
                if mode_key in seen_modes:
                    continue
                seen_modes.add(mode_key)
                deduped.append(item)
            selected_items = deduped

        async with self._session_factory() as session:
            known_names = await self._load_all_known_names(session)
            review_types: dict[str, str | None] = {}
            for item in selected_items:
                if item.entity_type == "ComplianceReview":
                    review_types[item.entity_id] = await self._load_compliance_review_type(
                        session, item.entity_id
                    )

        previews: list[RegressionExportItemPreview] = []
        lines: list[str] = []
        for item in selected_items:
            detail = await self._workbench_service.get_case_detail(
                raw_entity_type=item.entity_type,
                entity_id=item.entity_id,
            )
            preview = await self._build_preview_for_detail(
                detail=detail,
                known_names=known_names,
                raw_review_type=review_types.get(item.entity_id),
            )
            previews.append(preview)
            lines.append(json.dumps(preview.record, ensure_ascii=False))

        stamp = datetime.now(tz=UTC).strftime("%Y%m%d_%H%M%S")
        return RegressionExportResponse(
            total_records=len(previews),
            filename=f"wings_high_signal_regressions_{stamp}.jsonl",
            jsonl="\n".join(lines),
            records=previews,
        )
