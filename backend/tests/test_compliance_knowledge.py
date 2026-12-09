"""Real-PostgreSQL behavior tests for wings.compliance_knowledge (Ticket #19).

All persistence and pg_trgm search tests execute directly against real PostgreSQL
(`wings_eval` / `wings_eval_t3`) with zero SQLAlchemy or repository mocks.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import psycopg
import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.compliance_knowledge import (
    ComplianceKnowledgeService,
    load_compliance_rule_catalog,
    sync_compliance_rules,
)
from wings.shared import EvidenceSourceType, EvidenceVerificationStatus, RiskLevel

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)
REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"


def _get_eval_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL eval database not reachable: {exc}")


@pytest_asyncio.fixture
async def db_session() -> AsyncIterator[AsyncSession]:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with session_factory() as session:
            yield session
    finally:
        await engine.dispose()


def test_git_versioned_catalog_contains_curated_national_sh_and_sz_rules() -> None:
    catalog = load_compliance_rule_catalog(CONFIG_DIR)

    assert len(catalog.rules) >= 30
    assert catalog.rule_set_version

    jurisdictions = {rule.jurisdiction for rule in catalog.rules}
    assert jurisdictions == {"national", "SH", "SZ"}

    categories = {rule.category for rule in catalog.rules}
    expected_categories = {
        "labor_relationship",
        "employment_discrimination",
        "illegal_fees",
        "work_injury",
        "wage_dispute",
        "dispute_escalation",
        "tax_compliance",
        "minimum_wage",
        "overtime_and_rest",
        "payout_deduction",
    }
    assert expected_categories.issubset(categories)

    # Every (rule_code, version) pair must be unique
    refs = [rule.rule_ref for rule in catalog.rules]
    assert len(refs) == len(set(refs))


async def test_migration_creates_trgm_index_and_sync_is_idempotent(
    db_session: AsyncSession,
) -> None:
    # Verify GIN pg_trgm index exists on public.compliance_rules
    idx_rows = (
        await db_session.execute(
            text(
                """
                SELECT indexname, indexdef
                FROM pg_indexes
                WHERE schemaname = 'public' AND tablename = 'compliance_rules'
                """
            )
        )
    ).all()
    index_defs = {row[0]: row[1] for row in idx_rows}
    assert any(
        "gin_trgm_ops" in index_def and "searchable_text" in index_def
        for index_def in index_defs.values()
    ), f"Expected GIN pg_trgm index on searchable_text, found: {index_defs}"

    # First sync populates all active rules
    first = await sync_compliance_rules(db_session, config_dir=CONFIG_DIR)
    await db_session.commit()
    assert first.total_loaded >= 30

    # Second sync is strictly idempotent (zero inserts, zero updates)
    second = await sync_compliance_rules(db_session, config_dir=CONFIG_DIR)
    await db_session.commit()
    assert second.total_loaded == first.total_loaded
    assert second.inserted == 0
    assert second.updated == 0
    assert second.deactivated == 0
    assert second.rule_set_version == first.rule_set_version

    active_count = (
        await db_session.execute(
            text("SELECT count(*) FROM public.compliance_rules WHERE is_active = TRUE")
        )
    ).scalar_one()
    assert active_count == first.total_loaded


@pytest.mark.parametrize(
    ("text_input", "expected_codes", "expected_risk"),
    [
        (
            "今天在仓库搬货时不小心摔伤骨折，现在已经在医院住院了",
            {"NAT-INJURY-001"},
            RiskLevel.HIGH,
        ),
        (
            "你们拖欠工资半个月不发，再不结钱我明天就打12333举报并且找媒体曝光",
            {"NAT-WAGE-001", "NAT-ESC-001", "NAT-ESC-002"},
            RiskLevel.HIGH,
        ),
        (
            "门店要求先交工服押金200元，还要扣押身份证才能上岗",
            {"NAT-FEE-001"},
            RiskLevel.HIGH,
        ),
        (
            "急招夜间理货零工，限男性，35岁以上免谈，仅限上海户口",
            {"NAT-DISC-001", "NAT-DISC-002"},
            RiskLevel.HIGH,
        ),
        (
            "零工入场后必须服从全职考勤按正式员工管理，不得在其他平台接单",
            {"NAT-LABOR-001"},
            RiskLevel.HIGH,
        ),
        (
            "本次结算批次把公司正式员工转灵活用工发薪，存在虚开发票风险",
            {"NAT-TAX-810-01", "NAT-TAX-810-02"},
            RiskLevel.HIGH,
        ),
    ],
)
async def test_prescreen_detects_all_core_redlines_with_risk_floor_and_evidence(
    db_session: AsyncSession,
    text_input: str,
    expected_codes: set[str],
    expected_risk: RiskLevel,
) -> None:
    service = ComplianceKnowledgeService(db_session)
    result = await service.match_prescreen_rules(text_input)

    matched_codes = {item.rule_code for item in result.matched_rules}
    assert expected_codes.issubset(matched_codes)
    assert result.risk_floor == expected_risk
    assert len(result.evidence_index) == len(result.matched_rules)

    for entry in result.evidence_index:
        assert entry.source_type == EvidenceSourceType.COMPLIANCE_RULE
        assert "@" in entry.record_id
        assert entry.verified_facts["rule_code"] == entry.record_id.split("@", 1)[0]


async def test_prescreen_benign_text_returns_low_risk_and_empty_matches(
    db_session: AsyncSession,
) -> None:
    service = ComplianceKnowledgeService(db_session)
    result = await service.match_prescreen_rules(
        "您好，麻烦帮我查询一下12月6日在浦东张江门店的班次打卡工时和实发金额明细。"
    )

    assert result.matched_rules == []
    assert result.risk_floor == RiskLevel.LOW
    assert result.evidence_index == []


async def test_prescreen_respects_city_and_category_filters(
    db_session: AsyncSession,
) -> None:
    service = ComplianceKnowledgeService(db_session)

    sh_result = await service.match_prescreen_rules(
        "上海门店招聘小时工，每小时20元日结",
        city_code="SH",
    )
    assert any(item.rule_code == "CITY-SH-MINWAGE-001" for item in sh_result.matched_rules)
    assert sh_result.risk_floor == RiskLevel.HIGH

    # Filtering by unrelated category excludes minimum_wage rule
    filtered = await service.match_prescreen_rules(
        "上海门店招聘小时工，每小时20元日结",
        category="employment_discrimination",
        city_code="SH",
    )
    assert filtered.matched_rules == []
    assert filtered.risk_floor == RiskLevel.LOW


async def test_search_compliance_rules_pg_trgm_ranking_and_jurisdiction_scoping(
    db_session: AsyncSession,
) -> None:
    service = ComplianceKnowledgeService(db_session)

    sh_res = await service.search_compliance_rules("上海最低小时工资标准", city_code="SH")
    assert sh_res.tool == "search_compliance_rules"
    assert sh_res.empty_reason is None
    assert 1 <= len(sh_res.data) <= 5
    assert sh_res.data[0].rule_ref == "CITY-SH-MINWAGE-001@v2026.1"
    assert sh_res.evidence_index[0].source_type == EvidenceSourceType.COMPLIANCE_RULE
    assert sh_res.evidence_index[0].record_id == "CITY-SH-MINWAGE-001@v2026.1"
    assert sh_res.evidence_index[0].verified_facts["min_hourly_wage_cny"] == 25.0
    assert all(hit.jurisdiction in ("national", "SH") for hit in sh_res.data)

    sz_res = await service.search_compliance_rules("深圳法定节假日加班倍率", city_code="深圳")
    assert sz_res.empty_reason is None
    assert sz_res.data[0].rule_ref == "CITY-SZ-OT-001@v2026.1"
    assert sz_res.evidence_index[0].verified_facts["statutory_holiday_overtime_multiplier"] == 3.0
    assert all(hit.jurisdiction in ("national", "SZ") for hit in sz_res.data)


@pytest.mark.parametrize(
    ("query", "city_code", "expected_top_code"),
    [
        ("时薪底线", "SH", "CITY-SH-MINWAGE-001"),
        ("三倍工资", "SZ", "CITY-SZ-OT-001"),
        ("收押金 压证", None, "NAT-FEE-001"),
        ("变相雇佣 排他接单", None, "NAT-LABOR-001"),
        ("买票冲账 四流缺口", None, "NAT-TAX-810-01"),
    ],
)
async def test_search_compliance_rules_synonym_expansion_hits_expected_rule(
    db_session: AsyncSession,
    query: str,
    city_code: str | None,
    expected_top_code: str,
) -> None:
    service = ComplianceKnowledgeService(db_session)
    res = await service.search_compliance_rules(query, city_code=city_code)

    assert res.empty_reason is None
    assert len(res.data) >= 1
    assert res.data[0].rule_code == expected_top_code
    assert len(res.evidence_index) == len(res.data)


async def test_search_compliance_rules_category_filter_and_top_k_cap(
    db_session: AsyncSession,
) -> None:
    service = ComplianceKnowledgeService(db_session)
    res = await service.search_compliance_rules(
        "工资",
        category="minimum_wage",
        city_code="SH",
        top_k=10,
    )
    assert res.empty_reason is None
    assert 1 <= len(res.data) <= 5
    assert all(hit.category == "minimum_wage" for hit in res.data)


@pytest.mark.parametrize(
    ("query", "city_code"),
    [
        ("最低小时工资标准", "BJ"),
        ("加班费倍率", "杭州"),
        ("最低工资", "GZ"),
        ("北京最低小时工资标准", None),
        ("北京和上海两地用工", None),
        ("北京和上海两地用工", "SH"),
        ("深圳与杭州门店最低时薪", "SZ"),
    ],
)
async def test_search_compliance_rules_fail_closed_on_unsupported_jurisdiction(
    db_session: AsyncSession,
    query: str,
    city_code: str | None,
) -> None:
    service = ComplianceKnowledgeService(db_session)
    res = await service.search_compliance_rules(query, city_code=city_code)

    assert res.empty_reason == "unsupported_jurisdiction"
    assert res.data == []
    assert res.evidence_index == []


@pytest.mark.parametrize("query", ["火星宇宙飞船发射燃料配方", "   "])
async def test_search_compliance_rules_fail_closed_on_no_matching_rule(
    db_session: AsyncSession,
    query: str,
) -> None:
    service = ComplianceKnowledgeService(db_session)
    res = await service.search_compliance_rules(query, city_code="SH")

    assert res.empty_reason == "no_matching_rule"
    assert res.data == []
    assert res.evidence_index == []


async def test_verify_rule_citation_exact_match_and_numeric_mismatch_detection(
    db_session: AsyncSession,
) -> None:
    service = ComplianceKnowledgeService(db_session)

    # Exact match (int 25 matches float 25.0)
    ok = await service.verify_rule_citation(
        "CITY-SH-MINWAGE-001@v2026.1",
        {"min_hourly_wage_cny": 25, "min_monthly_wage_cny": 2740.0},
    )
    assert ok.status == EvidenceVerificationStatus.VERIFIED
    assert ok.exists is True
    assert ok.mismatched_fields == {}
    assert ok.verified_facts["min_hourly_wage_cny"] == 25.0

    # Hallucinated minimum hourly wage
    bad_wage = await service.verify_rule_citation(
        "CITY-SH-MINWAGE-001@v2026.1",
        {"min_hourly_wage_cny": 22.0},
    )
    assert bad_wage.status == EvidenceVerificationStatus.CITATION_MISMATCH
    assert bad_wage.exists is True
    assert "min_hourly_wage_cny" in bad_wage.mismatched_fields
    assert bad_wage.mismatched_fields["min_hourly_wage_cny"].expected == 25.0
    assert bad_wage.mismatched_fields["min_hourly_wage_cny"].claimed == 22.0

    # Hallucinated overtime multiplier
    bad_ot = await service.verify_rule_citation(
        "CITY-SZ-OT-001@v2026.1",
        {"statutory_holiday_overtime_multiplier": 2.5},
    )
    assert bad_ot.status == EvidenceVerificationStatus.CITATION_MISMATCH
    assert "statutory_holiday_overtime_multiplier" in bad_ot.mismatched_fields

    # Boolean mismatch (must never coerce bool to int)
    bad_bool = await service.verify_rule_citation(
        "NAT-FEE-001@v1.0",
        {"deposit_allowed": True},
    )
    assert bad_bool.status == EvidenceVerificationStatus.CITATION_MISMATCH
    assert "deposit_allowed" in bad_bool.mismatched_fields

    # Claiming an unverified/unknown parameter key fails closed
    unknown_key = await service.verify_rule_citation(
        "CITY-SH-MINWAGE-001@v2026.1",
        {"invented_bonus_cny": 500},
    )
    assert unknown_key.status == EvidenceVerificationStatus.CITATION_MISMATCH
    assert "invented_bonus_cny" in unknown_key.mismatched_fields

    # Non-existent version or malformed ref
    for bad_ref in ("CITY-SH-MINWAGE-001@v999.0", "FAKE-RULE-001@v1.0", "NO_VERSION_AT_SIGN"):
        missing = await service.verify_rule_citation(bad_ref)
        assert missing.status == EvidenceVerificationStatus.CITATION_MISMATCH
        assert missing.exists is False


async def test_get_city_parameters_returns_sh_and_sz_and_none_for_unsupported(
    db_session: AsyncSession,
) -> None:
    service = ComplianceKnowledgeService(db_session)

    sh = await service.get_city_parameters("上海")
    assert sh is not None
    assert sh.city_code == "SH"
    assert sh.parameters["min_hourly_wage_cny"] == 25.0
    assert sh.parameters["min_monthly_wage_cny"] == 2740.0
    assert sh.parameters["statutory_holiday_overtime_multiplier"] == 3.0
    assert sh.parameters["max_monthly_deduction_ratio"] == 0.2
    assert sh.parameters["deposit_allowed"] is False

    sz = await service.get_city_parameters("SZ")
    assert sz is not None
    assert sz.city_code == "SZ"
    assert sz.parameters["min_hourly_wage_cny"] == 23.7
    assert sz.parameters["min_monthly_wage_cny"] == 2520.0
    assert sz.parameters["max_payout_grace_days"] == 5

    assert await service.get_city_parameters("BJ") is None
    assert await service.get_city_parameters("national") is None


async def test_sync_deactivates_removed_rule_versions_and_restores_idempotently(
    db_session: AsyncSession,
    tmp_path: Path,
) -> None:
    # Ensure baseline catalog is synced first
    baseline = await sync_compliance_rules(db_session, config_dir=CONFIG_DIR)
    await db_session.commit()

    # Sync a reduced temporary catalog containing only one rule
    temp_rules_dir = tmp_path / "compliance_rules"
    temp_rules_dir.mkdir(parents=True)
    (temp_rules_dir / "subset.yaml").write_text(
        """
catalog_version: "2026.04-temp"
rules:
  - rule_code: "NAT-FEE-001"
    version: "v1.0"
    jurisdiction: "national"
    category: "illegal_fees"
    min_risk_level: "high"
    title: "严禁收取工服押金、入职保证金或扣押身份证件"
    citation_title: "《劳动合同法》第9条"
    summary: "严禁收取押金或扣押身份证件。"
    rewrite_guidance: "删除全部押金条款。"
    effective_from: "2025-01-01"
    match_patterns:
      keywords: ["工服押金"]
      regex: []
    search_keywords: ["工服押金"]
    synonyms: ["收押金"]
    numeric_params:
      deposit_allowed: false
""".strip(),
        encoding="utf-8",
    )

    try:
        reduced = await sync_compliance_rules(db_session, config_dir=tmp_path)
        await db_session.commit()
        assert reduced.total_loaded == 1
        assert reduced.deactivated == baseline.total_loaded - 1

        # Historical deactivated rows remain in PostgreSQL for audit trail
        total_rows = (
            await db_session.execute(text("SELECT count(*) FROM public.compliance_rules"))
        ).scalar_one()
        active_rows = (
            await db_session.execute(
                text("SELECT count(*) FROM public.compliance_rules WHERE is_active = TRUE")
            )
        ).scalar_one()
        assert total_rows >= baseline.total_loaded
        assert active_rows == 1
    finally:
        # Always restore the canonical Git catalog
        restored = await sync_compliance_rules(db_session, config_dir=CONFIG_DIR)
        await db_session.commit()
        assert restored.total_loaded == baseline.total_loaded


async def test_readonly_compliance_rules_api_listing_filters_and_auth_gate() -> None:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, config_dir=CONFIG_DIR)

    app = create_app(
        AppSettings(
            app_env="demo",
            database_url=db_url,
            demo_access_token=SecretStr("test-secret-token"),
            config_dir=CONFIG_DIR,
            frontend_dist_dir=None,
            use_fake_provider=True,
        )
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 1. Protected by DEMO_ACCESS_TOKEN
        unauth = await client.get("/api/v1/compliance-rules")
        assert unauth.status_code == 401

        headers = {"Authorization": "Bearer test-secret-token"}

        # 2. Full read-only listing returns >= 30 rules + SH & SZ city parameters
        full_resp = await client.get("/api/v1/compliance-rules", headers=headers)
        assert full_resp.status_code == 200
        body = full_resp.json()
        assert body["total"] >= 30
        assert len(body["rules"]) == body["total"]
        assert body["empty_reason"] is None
        assert body["supported_cities"] == ["SH", "SZ"]
        assert body["rule_set_version"]
        assert body["city_parameters"]["SH"]["parameters"]["min_hourly_wage_cny"] == 25.0
        assert body["city_parameters"]["SZ"]["parameters"]["min_hourly_wage_cny"] == 23.7

        # 3. Filter by city_code + category
        sh_resp = await client.get(
            "/api/v1/compliance-rules",
            params={"city_code": "SH", "category": "minimum_wage"},
            headers=headers,
        )
        assert sh_resp.status_code == 200
        sh_body = sh_resp.json()
        assert sh_body["total"] == 1
        assert sh_body["rules"][0]["rule_ref"] == "CITY-SH-MINWAGE-001@v2026.1"
        assert list(sh_body["city_parameters"].keys()) == ["SH"]

        # 4. Filter by city_code=SZ with include_national=true
        sz_resp = await client.get(
            "/api/v1/compliance-rules",
            params={"city_code": "SZ", "include_national": "true"},
            headers=headers,
        )
        assert sz_resp.status_code == 200
        sz_body = sz_resp.json()
        assert sz_body["total"] > 6
        assert all(rule["jurisdiction"] in ("national", "SZ") for rule in sz_body["rules"])

        # 5. Unsupported city_code fails closed
        bj_resp = await client.get(
            "/api/v1/compliance-rules",
            params={"city_code": "BJ"},
            headers=headers,
        )
        assert bj_resp.status_code == 200
        bj_body = bj_resp.json()
        assert bj_body["total"] == 0
        assert bj_body["rules"] == []
        assert bj_body["city_parameters"] == {}
        assert bj_body["empty_reason"] == "unsupported_jurisdiction"
