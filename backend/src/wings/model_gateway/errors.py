"""Gateway-specific domain errors inheriting from wings.shared.WingsError."""

from __future__ import annotations

from typing import Any, Literal

from wings.model_gateway.types import BudgetStatus
from wings.shared import WingsError


class ProviderCallError(WingsError):
    """Raised when an upstream LLM provider call fails."""

    default_code = "provider_call_error"

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model_id: str,
        status_code: int | None = None,
        retryable: bool = True,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged_details: dict[str, Any] = {
            "provider": provider,
            "model_id": model_id,
            "retryable": retryable,
        }
        if status_code is not None:
            merged_details["status_code"] = status_code
        if details is not None:
            merged_details.update(details)
        super().__init__(message, code=code or self.default_code, details=merged_details)
        self.provider = provider
        self.model_id = model_id
        self.status_code = status_code
        self.retryable = retryable


class ProviderTimeoutError(ProviderCallError):
    """Raised when connect (5s), first-token (10s), or total (30s) timeout is exceeded."""

    default_code = "provider_timeout"

    def __init__(
        self,
        message: str,
        *,
        provider: str,
        model_id: str,
        timeout_stage: Literal["connect", "first_token", "total"],
        details: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(details) if details is not None else {}
        merged["timeout_stage"] = timeout_stage
        super().__init__(
            message,
            provider=provider,
            model_id=model_id,
            retryable=True,
            code=self.default_code,
            details=merged,
        )
        self.timeout_stage = timeout_stage


class BudgetCircuitOpenError(WingsError):
    """Fail-Closed budget circuit breaker exception (turn / Ticket / daily / monthly)."""

    default_code = "budget_circuit_open"

    def __init__(
        self,
        message: str,
        *,
        scope: Literal["turn", "ticket", "daily", "monthly"],
        reason: str = "budget_circuit_open",
        budget_status: BudgetStatus | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(details) if details is not None else {}
        merged["reason"] = reason
        merged["scope"] = scope
        if budget_status is not None:
            merged["daily_spent_cny"] = str(budget_status.daily_spent_cny)
            merged["daily_budget_cny"] = str(budget_status.daily_budget_cny)
            merged["monthly_spent_cny"] = str(budget_status.monthly_spent_cny)
            merged["monthly_budget_cny"] = str(budget_status.monthly_budget_cny)
        super().__init__(message, code=reason, details=merged)
        self.reason = reason
        self.scope = scope
        self.budget_status = budget_status


class StructuredOutputDegradationError(WingsError):
    """Raised when all 3 structured output degradation stages fail (Fail-Closed to HITL)."""

    default_code = "structured_output_degradation_failed"

    def __init__(
        self,
        message: str,
        *,
        schema_name: str,
        stages_tried: list[str],
        last_error: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        merged = dict(details) if details is not None else {}
        merged.update(
            {
                "schema_name": schema_name,
                "stages_tried": list(stages_tried),
                "last_error": last_error,
            }
        )
        super().__init__(message, code=self.default_code, details=merged)
        self.schema_name = schema_name
        self.stages_tried = list(stages_tried)
        self.last_error = last_error
