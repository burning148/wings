"""Base domain error hierarchy for Wings (zero DB / zero LLM imports)."""

from __future__ import annotations

from typing import Any


class WingsError(Exception):
    """Base domain exception with machine-readable code and optional details."""

    default_code: str = "wings_error"

    def __init__(
        self,
        message: str,
        *,
        code: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.default_code
        self.details: dict[str, Any] = dict(details) if details is not None else {}


class DomainValidationError(WingsError):
    """Raised when domain invariants or value-object constraints are violated."""

    default_code = "domain_validation_error"


class AuthorizationError(WingsError):
    """Raised when an operator role lacks permission for the requested action."""

    default_code = "authorization_error"


class IdempotencyConflictError(WingsError):
    """Raised when an idempotent write conflicts with an existing persisted operation."""

    default_code = "idempotency_conflict"


class ConfigurationError(WingsError):
    """Raised on Fail-Fast startup or runtime configuration violations."""

    default_code = "configuration_error"


class EntityNotFoundError(WingsError):
    """Raised when a requested domain record or WorkItem does not exist."""

    default_code = "entity_not_found"


class AuthenticationError(WingsError):
    """Raised when authentication credentials or session state are invalid."""

    default_code = "unauthorized"


class InvalidOperationError(WingsError):
    """Raised when the requested operation is invalid for the target resource or payload."""

    default_code = "bad_request"


class ServiceUnavailableError(WingsError):
    """Raised when a required runtime service dependency is unavailable."""

    default_code = "service_unavailable"
