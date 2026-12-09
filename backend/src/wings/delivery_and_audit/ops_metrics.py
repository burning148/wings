"""Human-Ops telemetry aggregation for approval adoption/edit rate and AHT (ADR-0006).

Computes deterministic Phase 1 human-operations metrics directly from persisted immutable
`AuditEventRecord` rows in `wings.delivery_and_audit`:
- Adoption & Edit Rate = `(approved + edited_approved) / total_decided`
- Direct Adoption Rate, Edit Rate (minor vs substantial), Rejection Rate
- Mean `Edit & Approve` Diff ratio (`edit_diff.edit_ratio`)
- Handling Duration (AHT) average, P50, P95, min, max across terminal approval decisions
- Per-actor-role breakdown (`CaseSpecialist` vs `ComplianceReviewer`)
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, cast

from pydantic import BaseModel, ConfigDict, Field

from wings.delivery_and_audit.models import AuditEventRecord

_DECISION_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "approval_approved",
        "approval_edited_approved",
        "approval_rejected_takeover",
    }
)


def _compute_percentile(values: Sequence[int | float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(float(v) for v in values)
    rank = max(1, math.ceil((percentile / 100.0) * len(ordered)))
    return round(ordered[min(rank - 1, len(ordered) - 1)], 2)


def _empty_role_breakdown() -> dict[str, RoleOpsTelemetry]:
    return {}


class RoleOpsTelemetry(BaseModel):
    """Per-actor-role approval adoption/edit rate and AHT telemetry breakdown."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    actor_role: str
    total_decided: int = Field(ge=0)
    approved_count: int = Field(ge=0)
    edited_approved_count: int = Field(ge=0)
    rejected_takeover_count: int = Field(ge=0)
    adoption_and_edit_rate: float = Field(ge=0.0, le=1.0)
    avg_aht_seconds: float = Field(ge=0.0)


class HumanOpsTelemetrySummary(BaseModel):
    """Aggregated human-ops approval telemetry computed from persisted AuditEvents."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    total_decided: int = Field(ge=0)
    approved_count: int = Field(ge=0)
    edited_approved_count: int = Field(ge=0)
    minor_edit_approved_count: int = Field(ge=0)
    substantial_edit_approved_count: int = Field(ge=0)
    rejected_takeover_count: int = Field(ge=0)
    escalated_count: int = Field(ge=0)
    reopen_amend_count: int = Field(ge=0)

    adoption_and_edit_rate: float = Field(ge=0.0, le=1.0)
    direct_adoption_rate: float = Field(ge=0.0, le=1.0)
    edit_rate: float = Field(ge=0.0, le=1.0)
    rejection_rate: float = Field(ge=0.0, le=1.0)
    avg_edit_ratio: float = Field(ge=0.0, le=1.0)

    aht_sample_count: int = Field(ge=0)
    avg_aht_seconds: float = Field(ge=0.0)
    p50_aht_seconds: float = Field(ge=0.0)
    p95_aht_seconds: float = Field(ge=0.0)
    min_aht_seconds: int = Field(ge=0)
    max_aht_seconds: int = Field(ge=0)

    by_actor_role: dict[str, RoleOpsTelemetry] = Field(default_factory=_empty_role_breakdown)


def _extract_non_negative_int(payload: dict[str, Any], key: str) -> int | None:
    raw = payload.get(key)
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return max(int(raw), 0)
    return None


def compute_human_ops_telemetry(
    audit_events: Sequence[AuditEventRecord],
) -> HumanOpsTelemetrySummary:
    """Compute exact adoption/edit rate, edit diff average, and AHT from AuditEvent rows."""
    approved_count = 0
    edited_approved_count = 0
    minor_edit_approved_count = 0
    substantial_edit_approved_count = 0
    rejected_takeover_count = 0
    escalated_count = 0
    reopen_amend_count = 0

    edit_ratios: list[float] = []
    decision_ahts: list[int] = []

    role_buckets: dict[str, dict[str, Any]] = {}

    def _bucket(role: str) -> dict[str, Any]:
        return role_buckets.setdefault(
            role,
            {
                "approved": 0,
                "edited_approved": 0,
                "rejected_takeover": 0,
                "ahts": [],
            },
        )

    for event in audit_events:
        etype = event.event_type
        payload = event.payload or {}

        if etype == "approval_escalated":
            escalated_count += 1
            continue
        if etype == "reopen_and_amend":
            reopen_amend_count += 1
            continue
        if etype not in _DECISION_EVENT_TYPES:
            continue

        role_name = event.actor_role or "unknown"
        bucket = _bucket(role_name)
        aht_val = _extract_non_negative_int(payload, "aht_seconds")
        if aht_val is not None:
            decision_ahts.append(aht_val)
            cast(list[int], bucket["ahts"]).append(aht_val)

        if etype == "approval_approved":
            approved_count += 1
            bucket["approved"] = int(bucket["approved"]) + 1
        elif etype == "approval_edited_approved":
            edited_approved_count += 1
            bucket["edited_approved"] = int(bucket["edited_approved"]) + 1
            is_sub = bool(payload.get("is_substantial_edit", False))
            if is_sub:
                substantial_edit_approved_count += 1
            else:
                minor_edit_approved_count += 1
            raw_diff = payload.get("edit_diff")
            if isinstance(raw_diff, dict):
                raw_ratio = cast(dict[str, Any], raw_diff).get("edit_ratio")
                if isinstance(raw_ratio, (int, float)) and not isinstance(raw_ratio, bool):
                    edit_ratios.append(max(0.0, min(1.0, float(raw_ratio))))
        elif etype == "approval_rejected_takeover":
            rejected_takeover_count += 1
            bucket["rejected_takeover"] = int(bucket["rejected_takeover"]) + 1

    total_decided = approved_count + edited_approved_count + rejected_takeover_count
    if total_decided > 0:
        adoption_and_edit_rate = round((approved_count + edited_approved_count) / total_decided, 4)
        direct_adoption_rate = round(approved_count / total_decided, 4)
        edit_rate = round(edited_approved_count / total_decided, 4)
        rejection_rate = round(rejected_takeover_count / total_decided, 4)
    else:
        adoption_and_edit_rate = 0.0
        direct_adoption_rate = 0.0
        edit_rate = 0.0
        rejection_rate = 0.0

    avg_edit_ratio = round(sum(edit_ratios) / len(edit_ratios), 4) if edit_ratios else 0.0

    if decision_ahts:
        avg_aht = round(sum(decision_ahts) / len(decision_ahts), 2)
        p50_aht = _compute_percentile(decision_ahts, 50.0)
        p95_aht = _compute_percentile(decision_ahts, 95.0)
        min_aht = min(decision_ahts)
        max_aht = max(decision_ahts)
    else:
        avg_aht = 0.0
        p50_aht = 0.0
        p95_aht = 0.0
        min_aht = 0
        max_aht = 0

    by_role: dict[str, RoleOpsTelemetry] = {}
    for role_name, data in sorted(role_buckets.items()):
        r_app = int(data["approved"])
        r_edit = int(data["edited_approved"])
        r_rej = int(data["rejected_takeover"])
        r_total = r_app + r_edit + r_rej
        r_ahts = cast(list[int], data["ahts"])
        by_role[role_name] = RoleOpsTelemetry(
            actor_role=role_name,
            total_decided=r_total,
            approved_count=r_app,
            edited_approved_count=r_edit,
            rejected_takeover_count=r_rej,
            adoption_and_edit_rate=round((r_app + r_edit) / r_total, 4) if r_total > 0 else 0.0,
            avg_aht_seconds=round(sum(r_ahts) / len(r_ahts), 2) if r_ahts else 0.0,
        )

    return HumanOpsTelemetrySummary(
        total_decided=total_decided,
        approved_count=approved_count,
        edited_approved_count=edited_approved_count,
        minor_edit_approved_count=minor_edit_approved_count,
        substantial_edit_approved_count=substantial_edit_approved_count,
        rejected_takeover_count=rejected_takeover_count,
        escalated_count=escalated_count,
        reopen_amend_count=reopen_amend_count,
        adoption_and_edit_rate=adoption_and_edit_rate,
        direct_adoption_rate=direct_adoption_rate,
        edit_rate=edit_rate,
        rejection_rate=rejection_rate,
        avg_edit_ratio=avg_edit_ratio,
        aht_sample_count=len(decision_ahts),
        avg_aht_seconds=avg_aht,
        p50_aht_seconds=p50_aht,
        p95_aht_seconds=p95_aht,
        min_aht_seconds=min_aht,
        max_aht_seconds=max_aht,
        by_actor_role=by_role,
    )
