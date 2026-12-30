"""声明式 ToolSpec、ToolRegistry 及信任作用域 Schema 投影（ADR-0009）。"""

from __future__ import annotations

import copy
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, cast

from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from wings.model_gateway import ToolDefinition
from wings.platform.agent_runtime.types import (
    CallerTrustScope,
    PolicyDecision,
    PreflightOutcome,
    ToolExecutionContext,
    ToolInvocationResult,
    ToolRiskTier,
    ToolSideEffect,
)
from wings.shared import ActorRole, AuthorizationError, DomainValidationError

ToolHandler = Callable[
    [ToolExecutionContext, AsyncSession, BaseModel], Awaitable[ToolInvocationResult]
]
PolicyEvaluator = Callable[[ToolExecutionContext, BaseModel], PolicyDecision | None]
PreflightEvaluator = Callable[
    [ToolExecutionContext, AsyncSession, BaseModel], Awaitable[PreflightOutcome]
]
LedgerTargetLocker = Callable[
    [ToolExecutionContext, AsyncSession, BaseModel], Awaitable[int | None]
]

_ALLOWED_SUBJECT_BOUND_FIELDS: frozenset[str] = frozenset({"worker_id", "client_id", "site_id"})


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """单个只读或受控写操作工具的声明式定义。"""

    name: str
    description: str
    input_schema: type[BaseModel]
    handler: ToolHandler
    side_effect: ToolSideEffect = ToolSideEffect.READ_ONLY
    risk_tier: ToolRiskTier = ToolRiskTier.LOW
    allowed_scopes: frozenset[CallerTrustScope] = frozenset(
        {CallerTrustScope.SYSTEM_PIPELINE, CallerTrustScope.INTERNAL_STAFF}
    )
    subject_bound_fields: tuple[str, ...] = ()
    editable_fields: frozenset[str] = frozenset()
    required_permission: str | None = None
    required_approval_role: ActorRole | None = None
    required_approval_permission: str | None = None
    requires_data_scope_check: bool = False
    continue_reasoning_after_approval: bool = False
    action_title: str | None = None
    tags: frozenset[str] = frozenset()
    policy_evaluator: PolicyEvaluator | None = None
    preflight_evaluator: PreflightEvaluator | None = None
    lock_target: LedgerTargetLocker | None = None

    def __post_init__(self) -> None:
        normalized_name = self.name.strip()
        if not normalized_name:
            raise DomainValidationError("ToolSpec.name must not be empty")
        object.__setattr__(self, "name", normalized_name)

        if not self.description.strip():
            raise DomainValidationError(
                f"ToolSpec '{normalized_name}' description must not be empty"
            )
        if not self.allowed_scopes:
            raise DomainValidationError(
                f"ToolSpec '{normalized_name}' allowed_scopes must not be empty"
            )

        if (self.preflight_evaluator is not None or self.lock_target is not None) and (
            self.side_effect != ToolSideEffect.CONTROLLED_WRITE
            or self.preflight_evaluator is None
            or self.lock_target is None
        ):
            raise DomainValidationError("台账写工具必须同时声明只读预检和目标锁定")

        schema_fields = set(self.input_schema.model_fields.keys())
        for field_name in self.subject_bound_fields:
            if field_name not in _ALLOWED_SUBJECT_BOUND_FIELDS:
                raise DomainValidationError(
                    f"Unsupported subject_bound_field '{field_name}' in tool '{normalized_name}'",
                    details={"tool_name": normalized_name, "field": field_name},
                )
            if field_name not in schema_fields:
                raise DomainValidationError(
                    f"subject_bound_field '{field_name}' missing from input_schema "
                    f"of tool '{normalized_name}'",
                    details={"tool_name": normalized_name, "field": field_name},
                )

        unknown_editable = self.editable_fields - schema_fields
        if unknown_editable:
            raise DomainValidationError(
                f"editable_fields {sorted(unknown_editable)} missing from input_schema "
                f"of tool '{normalized_name}'",
                details={"tool_name": normalized_name, "fields": sorted(unknown_editable)},
            )

        overlap = self.editable_fields & set(self.subject_bound_fields)
        if overlap:
            raise DomainValidationError(
                f"subject_bound_fields {sorted(overlap)} must not be editable "
                f"in tool '{normalized_name}'",
                details={"tool_name": normalized_name, "fields": sorted(overlap)},
            )

    def allows_scope(self, scope: CallerTrustScope) -> bool:
        """在工具声明与执行入口统一判定信任域。"""
        return scope in self.allowed_scopes and (
            self.side_effect == ToolSideEffect.READ_ONLY or not scope.is_external
        )


class ToolRegistry:
    """统一管理工具元数据、作用域 Schema 投影与参数校验的注册表。"""

    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        """注册 ToolSpec；拒绝重复的工具名称。"""
        if spec.name in self._specs:
            raise DomainValidationError(
                f"Duplicate ToolSpec registration for '{spec.name}'",
                details={"tool_name": spec.name},
            )
        self._specs[spec.name] = spec

    def get(self, name: str) -> ToolSpec:
        """按名称检索已注册的 ToolSpec。"""
        spec = self._specs.get(name)
        if spec is None:
            raise DomainValidationError(
                f"Unknown tool '{name}'",
                details={"tool_name": name},
            )
        return spec

    def list_specs(
        self,
        *,
        scope: CallerTrustScope | None = None,
        tags: frozenset[str] | None = None,
        include_write: bool = True,
    ) -> tuple[ToolSpec, ...]:
        """按信任作用域、标签与副作用能力筛选已注册的 ToolSpec。"""
        matched: list[ToolSpec] = []
        for spec in self._specs.values():
            if scope is not None and not spec.allows_scope(scope):
                continue
            if not include_write and spec.side_effect == ToolSideEffect.CONTROLLED_WRITE:
                continue
            if tags is not None and not (spec.tags & tags):
                continue
            matched.append(spec)
        return tuple(matched)

    def export_tool_definitions(
        self,
        *,
        scope: CallerTrustScope,
        tags: frozenset[str] | None = None,
        include_write: bool = True,
    ) -> tuple[ToolDefinition, ...]:
        """为 LLM 导出 ToolDefinition，并物理剥离主体绑定字段。"""
        definitions: list[ToolDefinition] = []
        for spec in self.list_specs(scope=scope, tags=tags, include_write=include_write):
            schema = copy.deepcopy(spec.input_schema.model_json_schema())
            if scope != CallerTrustScope.INTERNAL_STAFF and spec.subject_bound_fields:
                bound_set = set(spec.subject_bound_fields)
                properties_raw = schema.get("properties")
                if isinstance(properties_raw, dict):
                    properties = cast(dict[str, Any], properties_raw)
                    for field_name in bound_set:
                        properties.pop(field_name, None)
                required_raw = schema.get("required")
                if isinstance(required_raw, list):
                    required_list = cast(list[Any], required_raw)
                    schema["required"] = [
                        item for item in required_list if item not in bound_set
                    ]
            definitions.append(
                ToolDefinition(
                    name=spec.name,
                    description=spec.description,
                    parameters_schema=schema,
                )
            )
        return tuple(definitions)

    def bind_and_validate_arguments(
        self,
        spec: ToolSpec,
        ctx: ToolExecutionContext,
        raw_arguments: Mapping[str, Any],
    ) -> BaseModel:
        """强制执行 CallerTrustScope 访问控制、注入主体绑定字段并校验输入。"""
        if not spec.allows_scope(ctx.trust_scope):
            raise AuthorizationError(
                f"Caller scope '{ctx.trust_scope.value}' is not permitted to invoke '{spec.name}'",
                details={"tool_name": spec.name, "trust_scope": ctx.trust_scope.value},
            )

        merged: dict[str, Any] = dict(raw_arguments)
        if ctx.trust_scope != CallerTrustScope.INTERNAL_STAFF and spec.subject_bound_fields:
            for field_name in spec.subject_bound_fields:
                bound_val = getattr(ctx, field_name, None)
                if bound_val is None or (isinstance(bound_val, str) and not bound_val.strip()):
                    raise DomainValidationError(
                        f"ToolExecutionContext missing required subject binding "
                        f"'{field_name}' for tool '{spec.name}'",
                        details={"tool_name": spec.name, "field": field_name},
                    )
                merged[field_name] = bound_val
        elif ctx.trust_scope == CallerTrustScope.INTERNAL_STAFF and spec.subject_bound_fields:
            for field_name in spec.subject_bound_fields:
                raw_val = merged.get(field_name)
                if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
                    bound_val = getattr(ctx, field_name, None)
                    if isinstance(bound_val, str) and bound_val.strip():
                        merged[field_name] = bound_val.strip()

        try:
            return spec.input_schema.model_validate(merged)
        except ValidationError as exc:
            raise DomainValidationError(
                f"工具 {spec.name} 的参数无效"
                if spec.preflight_evaluator
                else f"Invalid arguments for tool '{spec.name}': {exc}",
                details={"tool_name": spec.name},
            ) from exc

    def validate_edited_arguments(
        self,
        spec: ToolSpec,
        original_arguments: Mapping[str, Any],
        edited_fields: Mapping[str, Any],
    ) -> BaseModel:
        """根据 editable_fields 与 Pydantic Schema 校验「编辑并批准」覆写字段。"""
        disallowed = set(edited_fields.keys()) - spec.editable_fields
        if disallowed:
            raise DomainValidationError(
                f"Fields {sorted(disallowed)} are not editable for tool '{spec.name}'",
                details={"tool_name": spec.name, "disallowed_fields": sorted(disallowed)},
            )

        merged: dict[str, Any] = dict(original_arguments)
        merged.update(edited_fields)
        try:
            return spec.input_schema.model_validate(merged)
        except ValidationError as exc:
            raise DomainValidationError(
                f"工具 {spec.name} 的审批参数无效"
                if spec.preflight_evaluator
                else f"Invalid edited arguments for tool '{spec.name}': {exc}",
                details={"tool_name": spec.name},
            ) from exc
