"""用工企业（Client）合规档案维护的预检、行锁与追加式备注更新。"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.domain_ledger.models import Client
from wings.platform.agent_runtime import (
    CallerTrustScope,
    LedgerChange,
    LedgerTargetScope,
    PolicyDecision,
    PreconditionSnapshot,
    PreflightOutcome,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolSideEffect,
    ToolSpec,
)
from wings.shared import PermissionCode

_PROFILE_FIELDS = frozenset({"risk_tier", "contract_status", "compliance_notes"})


class UpdateClientComplianceProfileInput(BaseModel):
    """维护用工企业风险档位、合同状态或追加合规备注（仅限内部员工）。"""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    client_id: str = Field(min_length=1, max_length=64)
    risk_tier: Literal["low", "medium", "high"] | None = None
    contract_status: Literal["active", "suspended", "terminated"] | None = None
    compliance_notes: str | None = Field(default=None, max_length=1000)
    reason: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def _require_any_change(self) -> UpdateClientComplianceProfileInput:
        if not self.model_fields_set & _PROFILE_FIELDS:
            raise ValueError("至少填写风险档位、合同状态或合规备注中的一项")
        for name in ("risk_tier", "contract_status"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError("风险档位与合同状态不能清空")
        return self


async def _load_client(
    session: AsyncSession, client_id: str, *, lock: bool = False
) -> Client | None:
    query = (
        select(Client)
        .where(Client.id == client_id)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(query.with_for_update() if lock else query)).scalar_one_or_none()


async def _lock_client(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> int | None:
    del ctx
    args = cast(UpdateClientComplianceProfileInput, raw_args)
    client = await _load_client(session, args.client_id, lock=True)
    return client.version if client is not None else None


async def _preflight_update_client(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> PreflightOutcome:
    del ctx
    args = cast(UpdateClientComplianceProfileInput, raw_args)
    client = await _load_client(session, args.client_id)
    if client is None:
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="用工企业不存在")

    note_requested = "compliance_notes" in args.model_fields_set
    note_to_append = (args.compliance_notes or "").strip() if note_requested else ""
    if note_requested and not note_to_append:
        return PreflightOutcome(
            PolicyDecision.DENY,
            denial_reason="合规备注仅支持追加，禁止清空历史备注",
        )

    risk_changed = (
        "risk_tier" in args.model_fields_set
        and args.risk_tier is not None
        and args.risk_tier != client.risk_tier
    )
    contract_changed = (
        "contract_status" in args.model_fields_set
        and args.contract_status is not None
        and args.contract_status != client.contract_status
    )
    if not (risk_changed or contract_changed or note_to_append):
        return PreflightOutcome(PolicyDecision.DENY, denial_reason="拟议修改未改变用工企业合规档案")

    flags = tuple(
        flag
        for flag, hit in (
            ("client_risk_tier_change", risk_changed),
            ("client_contract_status_change", contract_changed),
        )
        if hit
    )
    return PreflightOutcome(
        PolicyDecision.REQUIRE_APPROVAL,
        required_permission=(
            PermissionCode.APPROVAL_RISK_HIGH.value
            if flags
            else PermissionCode.APPROVAL_TICKET_STANDARD.value
        ),
        high_impact_flags=flags,
        precondition_snapshot=PreconditionSnapshot(
            entity_type="Client",
            entity_id=client.id,
            expected_version=client.version,
            target_scopes=(LedgerTargetScope(client_id=client.id, site_id=None),),
            facts={
                "client_code": client.client_code,
                "risk_tier": client.risk_tier,
                "contract_status": client.contract_status,
                "compliance_notes": client.compliance_notes,
            },
        ),
    )


async def _update_client_profile(
    ctx: ToolExecutionContext, session: AsyncSession, raw_args: BaseModel
) -> ToolInvocationResult:
    args = cast(UpdateClientComplianceProfileInput, raw_args)
    client = await _load_client(session, args.client_id)
    assert client is not None
    before = {
        "risk_tier": client.risk_tier,
        "contract_status": client.contract_status,
        "compliance_notes": client.compliance_notes,
        "version": client.version,
    }
    if "risk_tier" in args.model_fields_set and args.risk_tier is not None:
        client.risk_tier = args.risk_tier
    if "contract_status" in args.model_fields_set and args.contract_status is not None:
        client.contract_status = args.contract_status
    note_to_append = (args.compliance_notes or "").strip()
    if note_to_append:
        client.compliance_notes = (
            f"{client.compliance_notes}\n{note_to_append}"
            if client.compliance_notes.strip()
            else note_to_append
        )
    client.version += 1
    client.updated_at = ctx.as_of or datetime.now(UTC)
    after = {
        "risk_tier": client.risk_tier,
        "contract_status": client.contract_status,
        "compliance_notes": client.compliance_notes,
        "version": client.version,
    }
    return ToolInvocationResult(
        ok=True,
        tool_name="update_client_compliance_profile",
        data={
            "client_id": client.id,
            "risk_tier": client.risk_tier,
            "contract_status": client.contract_status,
            "compliance_notes": client.compliance_notes,
            "version": client.version,
        },
        ledger_change=LedgerChange(before=before, after=after),
    )


UPDATE_CLIENT_COMPLIANCE_PROFILE_TOOL = ToolSpec(
    name="update_client_compliance_profile",
    action_title="维护用工企业合规档案",
    description=(
        "在内部工作会话中追加用工企业合规备注，或审批调整风险档位与合同状态。"
        "合规备注仅允许追加，严禁清空历史备注。"
    ),
    input_schema=UpdateClientComplianceProfileInput,
    handler=_update_client_profile,
    side_effect=ToolSideEffect.CONTROLLED_WRITE,
    allowed_scopes=frozenset({CallerTrustScope.INTERNAL_STAFF}),
    editable_fields=frozenset({"risk_tier", "compliance_notes", "reason"}),
    required_permission=PermissionCode.LEDGER_READ.value,
    tags=frozenset({"ledger_write"}),
    preflight_evaluator=_preflight_update_client,
    lock_target=_lock_client,
)
