"""面向 domain_ledger 的不可逆 PII 掩码与身份重叠摘要辅助函数。"""

from __future__ import annotations

import hashlib

from wings.shared import BANK_CARD_PLACEHOLDER, PiiRedactor

_IDENTITY_KEY_DOMAIN_TAG = "wings:client-employee-directory:identity-match:v1"


def mask_bank_card(bank_card_no: str) -> str:
    """返回银行卡号的不可逆展示掩码（如 6222****1001）。"""
    digits = "".join(ch for ch in bank_card_no if ch.isdigit())
    if len(digits) >= 12:
        return f"{digits[:4]}****{digits[-4:]}"
    return BANK_CARD_PLACEHOLDER


def mask_name(real_name: str) -> str:
    """委托 wings.shared.PiiRedactor 执行真实姓名展示掩码处理。"""
    return PiiRedactor.mask_name(real_name)


def mask_phone(mobile_phone: str) -> str:
    """委托 wings.shared.PiiRedactor 执行手机号展示掩码处理。"""
    return PiiRedactor.mask_phone(mobile_phone)


def compute_identity_match_key(id_card_no: str) -> str:
    """返回用于 ClientEmployeeDirectory 重叠校验的不可逆 SHA-256 摘要。"""
    normalized = id_card_no.strip().upper()
    payload = f"{_IDENTITY_KEY_DOMAIN_TAG}:{normalized}".encode()
    return hashlib.sha256(payload).hexdigest()
