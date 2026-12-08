"""Behavior tests for wings.shared.PiiRedactor (irreversible strong-identity PII masking)."""

from wings.shared import PiiRedactor


def test_redacts_chinese_mobile_phone_variants_irreversibly() -> None:
    redactor = PiiRedactor()
    samples = [
        ("联系电话13800001234请核实", "13800001234"),
        ("手机 139-0000-5678 打款失败", "139-0000-5678"),
        ("号码+86 150 0000 9876未收到短信", "150 0000 9876"),
    ]
    for raw_text, raw_phone in samples:
        redacted = redactor.redact_text(raw_text)
        assert raw_phone not in redacted
        digits_only = "".join(ch for ch in raw_phone if ch.isdigit())
        assert digits_only not in redacted
        assert "[PHONE_REDACTED]" in redacted


def test_redacts_id_cards_and_bank_cards_without_collision() -> None:
    redactor = PiiRedactor()
    raw_id_18 = "31011519920512123X"
    raw_id_15 = "310115920512123"
    raw_bank_plain = "6222020000001234567"
    raw_bank_grouped = "6222 0200 0000 1234 567"

    text = f"身份证{raw_id_18}，旧证{raw_id_15}，银行卡{raw_bank_plain}，另一张{raw_bank_grouped}。"
    redacted = redactor.redact_text(text)

    for secret in (raw_id_18, raw_id_15, raw_bank_plain, raw_bank_grouped):
        assert secret not in redacted
    assert redacted.count("[ID_CARD_REDACTED]") == 2
    assert redacted.count("[BANK_CARD_REDACTED]") == 2


def test_redacts_detailed_address_but_preserves_city_jurisdiction() -> None:
    redactor = PiiRedactor()
    detailed = "上海市浦东新区张杨路888弄3号楼1202室"
    detailed_sz = "广东省深圳市南山区高新南一道9号2栋501室"
    text = f"我在上海市和深圳市干过零工，目前住在{detailed}，之前住{detailed_sz}。"

    redacted = redactor.redact_text(text)
    assert "张杨路888弄" not in redacted
    assert "1202室" not in redacted
    assert "高新南一道9号" not in redacted
    assert "501室" not in redacted
    assert redacted.count("[ADDRESS_REDACTED]") == 2
    # City jurisdictions required for ComplianceRule filtering must remain intact
    assert "上海市" in redacted
    assert "深圳市" in redacted


def test_redacts_known_and_contextual_real_names() -> None:
    redactor = PiiRedactor()
    text = "我叫李明，本人欧阳明月反映2026-04-01班次工时少算，联系人：王芳，代领人张伟。"
    redacted = redactor.redact_text(text, known_names=("张伟", "欧阳明月"))

    for raw_name in ("李明", "欧阳明月", "王芳", "张伟"):
        assert raw_name not in redacted
    assert "我叫[NAME_REDACTED]" in redacted
    assert "联系人：[NAME_REDACTED]" in redacted
    assert "2026-04-01" in redacted


def test_preserves_anonymous_financial_attendance_and_domain_codes() -> None:
    redactor = PiiRedactor()
    text = (
        "工单WK-1001查询班次SH-20260401-01：出勤8.5小时，"
        "应发280.50元，加班费45.00元，依据规则CN_LABOR_001@v1，城市：深圳市。"
    )
    assert redactor.redact_text(text) == text


def test_redact_payload_recursively_without_mutating_input() -> None:
    redactor = PiiRedactor()
    payload = {
        "worker_name": "张伟",
        "phone": "13800001234",
        "nested": {
            "note": "身份证310115199205121234，住址上海市徐汇区漕溪北路88号1栋801室",
            "amount_cny": 280.5,
        },
        "items": ["银行卡6222020000001234567", 8.5, True],
    }

    redacted = redactor.redact_payload(payload, known_names=("张伟",))

    # Original payload untouched
    assert payload["worker_name"] == "张伟"
    assert payload["phone"] == "13800001234"

    # Redacted payload contains zero raw PII
    serialized = str(redacted)
    for secret in (
        "张伟",
        "13800001234",
        "310115199205121234",
        "漕溪北路88号",
        "6222020000001234567",
    ):
        assert secret not in serialized
    assert redacted["nested"]["amount_cny"] == 280.5
    assert redacted["items"][1] == 8.5
    assert redacted["items"][2] is True


def test_display_mask_helpers_are_irreversible() -> None:
    assert PiiRedactor.mask_phone("13800001234") == "138****1234"
    assert PiiRedactor.mask_phone("+86 138-0000-1234") == "138****1234"
    assert PiiRedactor.mask_name("张伟") == "张*"
    assert PiiRedactor.mask_name("欧阳明月") == "欧***"
    assert PiiRedactor.mask_name("A") == "*"
