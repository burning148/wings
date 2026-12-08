"""Behavior tests for wings.shared.IdempotencyKey."""

import pytest

from wings.shared import DomainValidationError, IdempotencyKey


def test_idempotency_key_canonical_storage_and_equality() -> None:
    key1 = IdempotencyKey(
        entity_type="Ticket",
        entity_id="TK-20260401-001",
        turn_no=1,
        action_type="create_approval",
    )
    key2 = IdempotencyKey(
        entity_type=" Ticket ",
        entity_id=" TK-20260401-001 ",
        turn_no=1,
        action_type=" create_approval ",
    )

    assert key1 == key2
    assert hash(key1) == hash(key2)
    assert key1.storage_key == "Ticket:TK-20260401-001:1:create_approval"
    assert key1.as_tuple() == ("Ticket", "TK-20260401-001", 1, "create_approval")
    assert IdempotencyKey.parse(key1.storage_key) == key1


@pytest.mark.parametrize(
    ("entity_type", "entity_id", "turn_no", "action_type"),
    [
        ("", "TK-1", 1, "send_outbound"),
        ("   ", "TK-1", 1, "send_outbound"),
        ("Ticket", "", 1, "send_outbound"),
        ("Ticket", "TK-1", -1, "send_outbound"),
        ("Ticket", "TK-1", 1, ""),
        ("Ticket:bad", "TK-1", 1, "send_outbound"),
        ("Ticket", "TK:1", 1, "send_outbound"),
        ("Ticket", "TK-1", 1, "send:outbound"),
    ],
)
def test_idempotency_key_rejects_invalid_components(
    entity_type: str,
    entity_id: str,
    turn_no: int,
    action_type: str,
) -> None:
    with pytest.raises(DomainValidationError):
        IdempotencyKey(
            entity_type=entity_type,
            entity_id=entity_id,
            turn_no=turn_no,
            action_type=action_type,
        )


def test_idempotency_key_parse_rejects_malformed_string() -> None:
    with pytest.raises(DomainValidationError):
        IdempotencyKey.parse("Ticket:TK-1:not_an_int:send_outbound")

    with pytest.raises(DomainValidationError):
        IdempotencyKey.parse("only:three:parts")
