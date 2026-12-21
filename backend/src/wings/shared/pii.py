"""Wings 不可逆强身份 PII 脱敏工具（ADR-0004）。

覆盖中国大陆手机号、居民身份证号、银行卡号、详细居住地址与真实姓名。
不构建可逆映射表，且不依赖数据库或 LLM 相关包。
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

# 18 位与 15 位中国居民身份证号（需在银行卡号之前匹配）
_ID_CARD_18_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
)
_ID_CARD_15_RE = re.compile(
    r"(?<!\d)[1-9]\d{5}\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}(?!\d)"
)

# 16 至 19 位银行卡号（连续数字或以空格/连字符分组）
_BANK_CARD_RE = re.compile(
    r"(?<!\d)(?:\d{4}[\s\-]){3}\d{4}(?:[\s\-]?\d{1,3})?(?!\d)|(?<!\d)\d{16,19}(?!\d)"
)

# 中国大陆手机号（纯数字、连字符、空格及可选 +86 前缀）
_MOBILE_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86[\s\-]?)?1[3-9]\d[\s\-]?\d{4}[\s\-]?\d{4}(?!\d)")

# 详细居住地址：需包含道路/小区与楼栋/单元/室号指示词，
# 以保留纯省市或行政区划名称（如“上海市”、“深圳市”）用于合规规则（ComplianceRule）匹配。
_DETAILED_ADDRESS_RE = re.compile(
    r"(?:[\u4e00-\u9fa5]{2,6}(?:省|市|自治区))?"
    r"(?:[\u4e00-\u9fa5]{2,8}(?:市|区|县|镇|乡))?"
    r"[\u4e00-\u9fa5]{2,14}(?:大道|路|街|道|巷|弄|村|社区|小区|花园|大厦|广场)"
    r"[\u4e00-\u9fa5\dA-Za-z\-]{1,24}(?:号楼|号院|号|栋|幢|座|单元|楼|层|室|弄)"
    r"(?:[\u4e00-\u9fa5\dA-Za-z\-]{0,20}(?:号楼|号院|号|栋|幢|座|单元|楼|层|室|弄))*"
)

# 上下文中文姓名介绍（如“我叫李明”、“姓名：王芳”、“联系人: 张三”）
_CONTEXTUAL_NAME_RE = re.compile(
    r"(?P<prefix>(?:我叫|姓名[:：\s]*|联系人[:：\s]*|收款人[:：\s]*))(?P<name>[\u4e00-\u9fa5]{2,4})"
)


class PiiRedactor:
    """无状态、不可逆的强身份 PII 脱敏器。"""

    def redact_text(self, text: str, *, known_names: Sequence[str] = ()) -> str:
        """对文本字符串中的所有强身份 PII 执行不可逆脱敏。"""
        if not text:
            return text

        result = text

        # 1. 精确匹配已知真实姓名（按长度降序，避免局部替换产生残留）
        cleaned_names = sorted(
            {name.strip() for name in known_names if name and name.strip()},
            key=len,
            reverse=True,
        )
        for name in cleaned_names:
            result = result.replace(name, NAME_PLACEHOLDER)

        # 2. 居民身份证号（先于银行卡匹配，确保 18 位身份证号分类准确）
        result = _ID_CARD_18_RE.sub(ID_CARD_PLACEHOLDER, result)
        result = _ID_CARD_15_RE.sub(ID_CARD_PLACEHOLDER, result)

        # 3. 银行卡号
        result = _BANK_CARD_RE.sub(BANK_CARD_PLACEHOLDER, result)

        # 4. 中国大陆手机号
        result = _MOBILE_PHONE_RE.sub(PHONE_PLACEHOLDER, result)

        # 5. 详细居住地址
        result = _DETAILED_ADDRESS_RE.sub(ADDRESS_PLACEHOLDER, result)

        # 6. 上下文中的真实姓名提及
        result = _CONTEXTUAL_NAME_RE.sub(rf"\g<prefix>{NAME_PLACEHOLDER}", result)

        return result

    def redact_payload(self, payload: Any, *, known_names: Sequence[str] = ()) -> Any:
        """递归脱敏嵌套字典/列表/元组中的字符串，不修改原输入对象。"""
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
        """返回中国大陆手机号的不可逆展示掩码（如 138****1234）。"""
        digits = "".join(ch for ch in phone if ch.isdigit())
        if digits.startswith("86") and len(digits) == 13:
            digits = digits[2:]
        if len(digits) == 11:
            return f"{digits[:3]}****{digits[-4:]}"
        return PHONE_PLACEHOLDER

    @staticmethod
    def mask_name(name: str) -> str:
        """返回真实姓名的不可逆展示掩码（如 张伟 -> 张*）。"""
        cleaned = name.strip()
        if len(cleaned) <= 1:
            return "*"
        return cleaned[0] + "*" * (len(cleaned) - 1)
