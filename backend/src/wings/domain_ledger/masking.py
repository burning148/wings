"""Irreversible PII masking and identity overlap digest helpers for domain_ledger."""

from __future__ import annotations

import hashlib

from wings.shared import BANK_CARD_PLACEHOLDER, PiiRedactor

_IDENTITY_KEY_DOMAIN_TAG = "wings:client-employee-directory:identity-match:v1"


def mask_bank_card(bank_card_no: str) -> str:
    """Return irreversible display mask for a bank card (e.g. 6222****1001)."""
    digits = "".join(ch for ch in bank_card_no if ch.isdigit())
    if len(digits) >= 12:
        return f"{digits[:4]}****{digits[-4:]}"
    return BANK_CARD_PLACEHOLDER


def mask_name(real_name: str) -> str:
    """Delegate real-name display masking to wings.shared.PiiRedactor."""
    return PiiRedactor.mask_name(real_name)


def mask_phone(mobile_phone: str) -> str:
    """Delegate mobile-phone display masking to wings.shared.PiiRedactor."""
    return PiiRedactor.mask_phone(mobile_phone)


def compute_identity_match_key(id_card_no: str) -> str:
    """Return irreversible SHA-256 digest used for ClientEmployeeDirectory overlap checks."""
    normalized = id_card_no.strip().upper()
    payload = f"{_IDENTITY_KEY_DOMAIN_TAG}:{normalized}".encode()
    return hashlib.sha256(payload).hexdigest()
