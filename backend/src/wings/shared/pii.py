"""Irreversible strong-identity PII redaction for Wings (ADR-0004).

Covers Chinese mobile numbers, resident ID cards, bank card numbers,
detailed residential addresses, and real names. Never builds a reversible
lookup map and never depends on DB or LLM packages.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, cast

PHONE_PLACEHOLDER = "[PHONE_REDACTED]"
ID_CARD_PLACEHOLDER = "[ID_CARD_REDACTED]"
BANK_CARD_PLACEHOLDER = "[BANK_CARD_REDACTED]"
ADDRESS_PLACEHOLDER = "[ADDRESS_REDACTED]"
NAME_PLACEHOLDER = "[NAME_REDACTED]"

# 18-digit and 15-digit Chinese Resident ID cards (matched before bank cards)
_ID_CARD_18_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
_ID_CARD_15_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}(?!\d)"
)

# 16 to 19 digit bank card numbers (contiguous or grouped by spaces/hyphens)
_BANK_CARD_RE = re.compile(
    r"(?<!\d)(?:\d{4}[\s\-]){3}\d{4}(?:[\s\-]?\d{1,3})?(?!\d)|(?<!\d)\d{16,19}(?!\d)"
)

# Chinese mainland mobile numbers (plain, hyphenated, spaced, with optional +86)
_MOBILE_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[\s\-]?)?1[3-9]\d[\s\-]?\d{4}[\s\-]?\d{4}(?!\d)")

# Detailed residential address: requires street/road/complex + building/unit/room indicator
# so bare city or district jurisdictions (e.g. "上海市", "深圳市") remain intact for ComplianceRule.
_DETAILED_ADDRESS_RE = re.compile(
    r"(?:[\u4e00-\u9fa5]{2,6}(?:省|市|自治区))?"
    r"(?:[\u4e00-\u9fa5]{2,8}(?:市|区|县|镇|乡))?"
    r"[\u4e00-\u9fa5]{2,14}(?:大道|路|街|道|巷|弄|村|社区|小区|花园|大厦|广场)"
    r"[\u4e00-\u9fa5\dA-Za-z\-]{1,24}(?:号楼|号院|号|栋|幢|座|单元|楼|层|室|弄)"
    r"(?:[\u4e00-\u9fa5\dA-Za-z\-]{0,20}(?:号楼|号院|号|栋|幢|座|单元|楼|层|室|弄))*"
)

# Contextual Chinese name introductions (e.g. "我叫李明", "姓名：王芳", "联系人: 张三")
_CONTEXTUAL_NAME_RE = re.compile(
    r"(?P<prefix>(?:我叫|姓名[:：\s]*|联系人[:：\s]*|收款人[:：\s]*))(?P<name>[\u4e00-\u9fa5]{2,4})"
)


class PiiRedactor:
    """Stateless, irreversible strong-identity PII redactor."""

    def redact_text(self, text: str, *, known_names: Sequence[str] = ()) -> str:
        """Irreversibly redact all strong-identity PII from a text string."""
        if not text:
            return text

        result = text

        # 1. Exact known real names (longest-first to avoid partial replacement artifacts)
        cleaned_names = sorted(
            {name.strip() for name in known_names if name and name.strip()},
            key=len,
            reverse=True,
        )
        for name in cleaned_names:
            result = result.replace(name, NAME_PLACEHOLDER)

        # 2. Resident ID cards (before bank cards so 18-digit IDs are typed accurately)
        result = _ID_CARD_18_RE.sub(ID_CARD_PLACEHOLDER, result)
        result = _ID_CARD_15_RE.sub(ID_CARD_PLACEHOLDER, result)

        # 3. Bank card numbers
        result = _BANK_CARD_RE.sub(BANK_CARD_PLACEHOLDER, result)

        # 4. Chinese mobile phone numbers
        result = _MOBILE_PHONE_RE.sub(PHONE_PLACEHOLDER, result)

        # 5. Detailed residential addresses
        result = _DETAILED_ADDRESS_RE.sub(ADDRESS_PLACEHOLDER, result)

        # 6. Contextual real name mentions
        result = _CONTEXTUAL_NAME_RE.sub(rf"\g<prefix>{NAME_PLACEHOLDER}", result)

        return result

    def redact_payload(self, payload: Any, *, known_names: Sequence[str] = ()) -> Any:
        """Recursively redact strings inside nested dicts/lists/tuples without mutating input."""
        if isinstance(payload, str):
            return self.redact_text(payload, known_names=known_names)
        if isinstance(payload, Mapping):
            typed_mapping = cast(Mapping[Any, Any], payload)
            return {
                key: self.redact_payload(value, known_names=known_names)
                for key, value in typed_mapping.items()
            }
        if isinstance(payload, list):
            typed_list = cast(list[Any], payload)
            return [self.redact_payload(item, known_names=known_names) for item in typed_list]
        if isinstance(payload, tuple):
            typed_tuple = cast(tuple[Any, ...], payload)
            return tuple(self.redact_payload(item, known_names=known_names) for item in typed_tuple)
        return payload

    @staticmethod
    def mask_phone(phone: str) -> str:
        """Return irreversible display mask for a Chinese mobile phone (e.g. 138****1234)."""
        digits = "".join(ch for ch in phone if ch.isdigit())
        if digits.startswith("86") and len(digits) == 13:
            digits = digits[2:]
        if len(digits) == 11:
            return f"{digits[:3]}****{digits[-4:]}"
        return PHONE_PLACEHOLDER

    @staticmethod
    def mask_name(name: str) -> str:
        """Return irreversible display mask for a real name (e.g. 张伟 -> 张*)."""
        cleaned = name.strip()
        if len(cleaned) <= 1:
            return "*"
        return cleaned[0] + "*" * (len(cleaned) - 1)
