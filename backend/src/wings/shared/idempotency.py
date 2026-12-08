"""Business idempotency key value object (ADR-0003 / ADR-0004)."""

from __future__ import annotations

from dataclasses import dataclass

from wings.shared.errors import DomainValidationError


def _normalize_segment(value: str, field_name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise DomainValidationError(
            f"IdempotencyKey.{field_name} must not be empty",
            details={"field": field_name},
        )
    if ":" in normalized:
        raise DomainValidationError(
            f"IdempotencyKey.{field_name} must not contain ':'",
            details={"field": field_name},
        )
    return normalized


@dataclass(frozen=True, slots=True)
class IdempotencyKey:
    """Collision-free business idempotency key: (entity_type, entity_id, turn_no, action_type)."""

    entity_type: str
    entity_id: str
    turn_no: int
    action_type: str

    def __post_init__(self) -> None:
        entity_type = _normalize_segment(self.entity_type, "entity_type")
        entity_id = _normalize_segment(self.entity_id, "entity_id")
        action_type = _normalize_segment(self.action_type, "action_type")
        if self.turn_no < 0:
            raise DomainValidationError(
                "IdempotencyKey.turn_no must be >= 0",
                details={"field": "turn_no", "value": self.turn_no},
            )
        object.__setattr__(self, "entity_type", entity_type)
        object.__setattr__(self, "entity_id", entity_id)
        object.__setattr__(self, "action_type", action_type)

    @property
    def storage_key(self) -> str:
        """Canonical string representation for DB unique constraints."""
        return f"{self.entity_type}:{self.entity_id}:{self.turn_no}:{self.action_type}"

    def as_tuple(self) -> tuple[str, str, int, str]:
        """Return components as a 4-tuple."""
        return (self.entity_type, self.entity_id, self.turn_no, self.action_type)

    @classmethod
    def parse(cls, raw: str) -> IdempotencyKey:
        """Parse a canonical storage key back into an IdempotencyKey."""
        parts = raw.split(":")
        if len(parts) != 4:
            raise DomainValidationError(
                "Malformed IdempotencyKey storage string; expected 4 ':'-delimited parts",
                details={"raw": raw},
            )
        entity_type, entity_id, turn_str, action_type = parts
        try:
            turn_no = int(turn_str)
        except ValueError as exc:
            raise DomainValidationError(
                "Malformed IdempotencyKey turn_no; must be an integer",
                details={"raw": raw, "turn_no": turn_str},
            ) from exc
        return cls(
            entity_type=entity_type,
            entity_id=entity_id,
            turn_no=turn_no,
            action_type=action_type,
        )
