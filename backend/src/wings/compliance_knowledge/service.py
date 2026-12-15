"""Deep module service exposing the narrow ComplianceRule public interface.

Depends strictly on wings.shared and PostgreSQL (public.compliance_rules with pg_trgm).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import func, literal, select
from sqlalchemy.ext.asyncio import AsyncSession

from wings.compliance_knowledge.models import ComplianceRuleRecord
from wings.compliance_knowledge.schemas import (
    SUPPORTED_CITIES,
    CitationVerificationResult,
    CityParametersSummary,
    ComplianceRuleView,
    EvidenceIndexEntry,
    FieldMismatch,
    PrescreenMatchItem,
    PrescreenMatchResult,
    RuleSearchHit,
    RuleSearchResult,
    ScalarFactValue,
    SupportedJurisdiction,
    normalize_jurisdiction,
)
from wings.shared import EvidenceVerificationStatus, RiskLevel

_RISK_SORT_WEIGHT: dict[RiskLevel, int] = {
    RiskLevel.HIGH: 0,
    RiskLevel.MEDIUM: 1,
    RiskLevel.LOW: 2,
}

_MAX_SEARCH_TOP_K: int = 5
_MIN_TRGM_SCORE_THRESHOLD: float = 0.14

_UNSUPPORTED_CITY_TOKENS: tuple[str, ...] = (
    "北京",
    "广州",
    "杭州",
    "成都",
    "重庆",
    "南京",
    "武汉",
    "天津",
    "苏州",
    "西安",
    "长沙",
    "郑州",
    "青岛",
    "厦门",
    "东莞",
    "佛山",
    "宁波",
    "合肥",
)

# Curated domain synonym groups (ADR-0005: deterministic expansion without external embeddings).
_CURATED_SYNONYM_MAP: dict[str, tuple[str, ...]] = {
    "时薪底线": ("小时最低工资", "最低工资", "最低时薪"),
    "最低时薪": ("小时最低工资", "最低工资", "时薪底线"),
    "最低工资": ("小时最低工资", "月最低工资", "最低时薪"),
    "三倍工资": ("法定节假日", "加班倍率", "加班费"),
    "双倍工资": ("休息日", "加班倍率", "加班费"),
    "加班费": ("加班倍率", "法定节假日", "休息日"),
    "收押金": ("工服押金", "入职保证金", "扣押身份证"),
    "押金": ("工服押金", "入职保证金", "禁止押金"),
    "压证": ("扣押身份证", "押身份证", "工服押金"),
    "变相雇佣": ("支配性劳动管理", "事实劳动关系", "全职考勤"),
    "排他接单": ("支配性劳动管理", "不得在其他平台接单", "事实劳动关系"),
    "假外包": ("支配性劳动管理", "个体工商户", "指导性案例"),
    "买票冲账": ("四流合一", "虚开发票", "国务院令810号"),
    "四流缺口": ("四流合一", "合同流", "发票流", "资金流"),
    "正式员工重叠": ("在册员工转灵活用工", "工资拆分", "ClientEmployeeDirectory"),
    "欠薪": ("拖欠工资", "克扣工资", "不发工资"),
    "受伤": ("工伤", "职业伤害保障", "摔伤"),
    "工伤": ("职业伤害保障", "摔伤", "骨折"),
    "举报": ("12333", "劳动仲裁", "劳动监察"),
    "维权": ("12333", "劳动仲裁", "媒体曝光"),
    "性别限制": ("性别歧视", "限男性", "就业促进法"),
    "刷脸": ("人脸识别考勤", "网信办19号令", "替代方案"),
    "高温补贴": ("高温津贴", "防暑降温", "35度"),
}

_QUERY_SPLIT_RE = re.compile(r"[\s,，。；;、/|]+")


def _extract_query_terms(raw_query: str) -> list[str]:
    """Tokenize query and deterministically append curated domain synonyms."""
    cleaned = raw_query.strip()
    if not cleaned:
        return []

    terms: list[str] = [cleaned]
    seen: set[str] = {cleaned.lower()}

    for part in _QUERY_SPLIT_RE.split(cleaned):
        token = part.strip()
        if len(token) >= 2 and token.lower() not in seen:
            seen.add(token.lower())
            terms.append(token)

    for trigger, expansions in _CURATED_SYNONYM_MAP.items():
        if trigger in cleaned:
            for exp in expansions:
                if exp.lower() not in seen:
                    seen.add(exp.lower())
                    terms.append(exp)

    return terms[:12]


def _query_mentions_unsupported_city(query: str) -> bool:
    return any(city in query for city in _UNSUPPORTED_CITY_TOKENS)


def _facts_match_exact(expected: ScalarFactValue, claimed: Any) -> bool:
    """Strict deterministic equality check without Python bool-as-int coercion."""
    if isinstance(expected, bool) or isinstance(claimed, bool):
        return isinstance(expected, bool) and isinstance(claimed, bool) and expected is claimed
    if isinstance(expected, (int, float)) and isinstance(claimed, (int, float)):
        return math.isclose(float(expected), float(claimed), rel_tol=0.0, abs_tol=1e-6)
    if isinstance(expected, str) and isinstance(claimed, str):
        return expected.strip() == claimed.strip()
    return False


def _coerce_scalar_for_report(value: Any) -> ScalarFactValue | None:
    if isinstance(value, (bool, int, float, str)):
        return value
    if value is None:
        return None
    return str(value)


def _record_to_view(record: ComplianceRuleRecord) -> ComplianceRuleView:
    jurisdiction = cast(SupportedJurisdiction, record.jurisdiction)
    return ComplianceRuleView(
        rule_code=record.rule_code,
        version=record.version,
        rule_ref=f"{record.rule_code}@{record.version}",
        jurisdiction=jurisdiction,
        category=record.category,
        min_risk_level=RiskLevel(record.min_risk_level),
        title=record.title,
        citation_title=record.citation_title,
        summary=record.summary,
        rewrite_guidance=record.rewrite_guidance,
        search_keywords=list(record.search_keywords or []),
        synonyms=list(record.synonyms or []),
        numeric_params=dict(record.numeric_params or {}),
        effective_from=record.effective_from,
        effective_to=record.effective_to,
        is_active=record.is_active,
        rule_set_version=record.rule_set_version,
    )


def _string_list(mapping: dict[str, Any], key: str) -> list[str]:
    raw: Any = mapping.get(key)
    if not isinstance(raw, list):
        return []
    return [item for item in cast(list[Any], raw) if isinstance(item, str)]


def _match_rule_patterns(text: str, match_patterns: dict[str, Any]) -> list[str]:
    """Deterministically evaluate keywords and regex triggers against full input text."""
    if not text or not match_patterns:
        return []

    lowered = text.lower()
    for excluded in _string_list(match_patterns, "exclude_keywords"):
        if excluded.strip() and excluded.lower() in lowered:
            return []

    hits: list[str] = []
    seen: set[str] = set()

    for kw in _string_list(match_patterns, "keywords"):
        cleaned = kw.strip()
        if cleaned and cleaned.lower() in lowered and cleaned not in seen:
            seen.add(cleaned)
            hits.append(cleaned)

    for pattern in _string_list(match_patterns, "regex"):
        if not pattern.strip():
            continue
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match is not None:
            matched_text = match.group(0).strip()
            if matched_text and matched_text not in seen:
                seen.add(matched_text)
                hits.append(matched_text)

    return hits


class ComplianceKnowledgeService:
    """Narrow public facade for ComplianceRule prescreening, pg_trgm search, and verification."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_active_rule_set_version(self) -> str:
        """Return the active version hash of persisted ComplianceRules."""
        return await self._resolve_rule_set_version()

    async def _resolve_rule_set_version(self) -> str:
        stmt = (
            select(ComplianceRuleRecord.rule_set_version)
            .where(ComplianceRuleRecord.is_active.is_(True))
            .order_by(ComplianceRuleRecord.rule_code.asc())
            .limit(1)
        )
        version = (await self._session.execute(stmt)).scalar_one_or_none()
        return version or "uninitialized"

    async def match_prescreen_rules(
        self,
        text: str,
        *,
        category: str | None = None,
        city_code: str | None = None,
    ) -> PrescreenMatchResult:
        """Method 1: Deterministic pre-screen matcher returning hits, risk floor, and citations."""
        stmt = select(ComplianceRuleRecord).where(ComplianceRuleRecord.is_active.is_(True))

        if category is not None and category.strip():
            stmt = stmt.where(ComplianceRuleRecord.category == category.strip())

        if city_code is not None and city_code.strip():
            try:
                normalized_city = normalize_jurisdiction(city_code)
            except ValueError:
                # Even for unsupported cities, national redlines must still fire.
                normalized_city = "national"
            if normalized_city == "national":
                stmt = stmt.where(ComplianceRuleRecord.jurisdiction == "national")
            elif normalized_city is not None:
                stmt = stmt.where(
                    ComplianceRuleRecord.jurisdiction.in_(["national", normalized_city])
                )

        stmt = stmt.order_by(
            ComplianceRuleRecord.rule_code.asc(),
            ComplianceRuleRecord.version.asc(),
        )
        records = list((await self._session.execute(stmt)).scalars().all())
        rule_set_version = (
            records[0].rule_set_version if records else await self._resolve_rule_set_version()
        )

        matched_pairs: list[tuple[PrescreenMatchItem, EvidenceIndexEntry]] = []
        risk_floor = RiskLevel.LOW

        for record in records:
            triggers = _match_rule_patterns(text, record.match_patterns)
            if not triggers:
                continue
            view = _record_to_view(record)
            risk_floor = RiskLevel.escalate(risk_floor, view.min_risk_level)
            item = PrescreenMatchItem(
                rule_code=view.rule_code,
                version=view.version,
                rule_ref=view.rule_ref,
                jurisdiction=view.jurisdiction,
                category=view.category,
                min_risk_level=view.min_risk_level,
                title=view.title,
                citation_title=view.citation_title,
                summary=view.summary,
                rewrite_guidance=view.rewrite_guidance,
                matched_triggers=triggers,
                numeric_params=view.numeric_params,
            )
            matched_pairs.append((item, view.to_evidence_entry()))

        matched_pairs.sort(
            key=lambda pair: (
                _RISK_SORT_WEIGHT[pair[0].min_risk_level],
                pair[0].rule_code,
                pair[0].version,
            )
        )

        return PrescreenMatchResult(
            matched_rules=[pair[0] for pair in matched_pairs],
            risk_floor=risk_floor,
            evidence_index=[pair[1] for pair in matched_pairs],
            rule_set_version=rule_set_version,
        )

    async def search_compliance_rules(
        self,
        query: str,
        *,
        category: str | None = None,
        city_code: str | None = None,
        top_k: int = _MAX_SEARCH_TOP_K,
    ) -> RuleSearchResult:
        """Method 2: Structured filter + PostgreSQL native pg_trgm + curated synonym search."""
        as_of = datetime.now(tz=UTC).isoformat()
        rule_set_version = await self._resolve_rule_set_version()

        normalized_city: SupportedJurisdiction | None
        try:
            normalized_city = normalize_jurisdiction(city_code)
        except ValueError:
            return RuleSearchResult(
                as_of=as_of,
                data=[],
                empty_reason="unsupported_jurisdiction",
                evidence_index=[],
                rule_set_version=rule_set_version,
            )

        cleaned_query = query.strip()
        if cleaned_query and _query_mentions_unsupported_city(cleaned_query):
            return RuleSearchResult(
                as_of=as_of,
                data=[],
                empty_reason="unsupported_jurisdiction",
                evidence_index=[],
                rule_set_version=rule_set_version,
            )

        terms = _extract_query_terms(cleaned_query)
        if not terms:
            return RuleSearchResult(
                as_of=as_of,
                data=[],
                empty_reason="no_matching_rule",
                evidence_index=[],
                rule_set_version=rule_set_version,
            )

        # Infer SH/SZ scoping when caller omits city_code but explicitly names SH/SZ in query
        effective_city = normalized_city
        if effective_city is None:
            if "上海" in cleaned_query and "深圳" not in cleaned_query:
                effective_city = "SH"
            elif "深圳" in cleaned_query and "上海" not in cleaned_query:
                effective_city = "SZ"

        # Compute PostgreSQL native pg_trgm similarity & word_similarity across query & synonyms
        trgm_expressions = [
            func.similarity(literal(cleaned_query), ComplianceRuleRecord.searchable_text)
        ]
        for term in terms:
            trgm_expressions.append(
                func.word_similarity(literal(term), ComplianceRuleRecord.searchable_text)
            )
        pg_trgm_score_expr = (
            func.greatest(*trgm_expressions) if len(trgm_expressions) > 1 else trgm_expressions[0]
        ).label("trgm_score")

        stmt = select(ComplianceRuleRecord, pg_trgm_score_expr).where(
            ComplianceRuleRecord.is_active.is_(True)
        )

        if category is not None and category.strip():
            stmt = stmt.where(ComplianceRuleRecord.category == category.strip())

        if effective_city == "national":
            stmt = stmt.where(ComplianceRuleRecord.jurisdiction == "national")
        elif effective_city in ("SH", "SZ"):
            stmt = stmt.where(ComplianceRuleRecord.jurisdiction.in_(["national", effective_city]))

        rows = (await self._session.execute(stmt)).all()
        if not rows:
            return RuleSearchResult(
                as_of=as_of,
                data=[],
                empty_reason="no_matching_rule",
                evidence_index=[],
                rule_set_version=rule_set_version,
            )

        scored_candidates: list[tuple[float, ComplianceRuleView]] = []
        lowered_terms = [t.lower() for t in terms]

        for record, raw_trgm_score in rows:
            trgm_score = float(raw_trgm_score or 0.0)
            view = _record_to_view(record)

            # Deterministic bonus for exact keyword/synonym/title matches on curated terms
            searchable_lower = record.searchable_text.lower()
            keyword_pool = {
                *(kw.lower() for kw in view.search_keywords),
                *(syn.lower() for syn in view.synonyms),
            }
            exact_pool_hits = sum(
                1
                for term in lowered_terms
                if term in keyword_pool or any(term in candidate for candidate in keyword_pool)
            )
            substring_hits = sum(1 for term in lowered_terms if term in searchable_lower)

            if (
                trgm_score < _MIN_TRGM_SCORE_THRESHOLD
                and exact_pool_hits == 0
                and substring_hits == 0
            ):
                continue

            city_bonus = 0.0
            if effective_city in ("SH", "SZ") and view.jurisdiction == effective_city:
                city_bonus = 0.15

            combined_score = round(
                trgm_score + 0.12 * exact_pool_hits + 0.05 * substring_hits + city_bonus,
                4,
            )
            scored_candidates.append((combined_score, view))

        if not scored_candidates:
            return RuleSearchResult(
                as_of=as_of,
                data=[],
                empty_reason="no_matching_rule",
                evidence_index=[],
                rule_set_version=rule_set_version,
            )

        scored_candidates.sort(key=lambda pair: (-pair[0], pair[1].rule_code, pair[1].version))
        effective_top_k = max(1, min(top_k, _MAX_SEARCH_TOP_K))
        top_candidates = scored_candidates[:effective_top_k]

        hits = [
            RuleSearchHit(
                rule_ref=view.rule_ref,
                rule_code=view.rule_code,
                version=view.version,
                jurisdiction=view.jurisdiction,
                category=view.category,
                min_risk_level=view.min_risk_level,
                title=view.title,
                citation_title=view.citation_title,
                summary=view.summary,
                rewrite_guidance=view.rewrite_guidance,
                numeric_params=view.numeric_params,
                score=score,
            )
            for score, view in top_candidates
        ]
        evidence_index = [view.to_evidence_entry() for _, view in top_candidates]

        return RuleSearchResult(
            as_of=as_of,
            data=hits,
            empty_reason=None,
            evidence_index=evidence_index,
            rule_set_version=rule_set_version,
        )

    async def verify_rule_citation(
        self,
        rule_ref: str,
        claimed_facts: Mapping[str, Any] | None = None,
    ) -> CitationVerificationResult:
        """Method 3a: Verify exact rule_code@version existence and key parameter equality."""
        cleaned_ref = rule_ref.strip()
        if "@" not in cleaned_ref:
            return CitationVerificationResult(
                rule_ref=cleaned_ref,
                status=EvidenceVerificationStatus.CITATION_MISMATCH,
                exists=False,
                detail="Malformed ComplianceRule reference: expected 'RULE_CODE@version'",
            )

        rule_code, version = cleaned_ref.split("@", 1)
        if not rule_code or not version:
            return CitationVerificationResult(
                rule_ref=cleaned_ref,
                status=EvidenceVerificationStatus.CITATION_MISMATCH,
                exists=False,
                detail="Malformed ComplianceRule reference: empty rule_code or version",
            )

        stmt = select(ComplianceRuleRecord).where(
            ComplianceRuleRecord.rule_code == rule_code,
            ComplianceRuleRecord.version == version,
        )
        record = (await self._session.execute(stmt)).scalar_one_or_none()
        if record is None:
            return CitationVerificationResult(
                rule_ref=cleaned_ref,
                status=EvidenceVerificationStatus.CITATION_MISMATCH,
                exists=False,
                detail=f"ComplianceRule '{cleaned_ref}' does not exist in authoritative catalog",
            )

        view = _record_to_view(record)
        verified_facts = view.to_verified_facts()
        mismatched_fields: dict[str, FieldMismatch] = {}

        if claimed_facts:
            for field_name, claimed_value in claimed_facts.items():
                if field_name not in verified_facts:
                    mismatched_fields[field_name] = FieldMismatch(
                        expected=None,
                        claimed=_coerce_scalar_for_report(claimed_value),
                        reason="field_not_present_in_rule",
                    )
                    continue
                expected_value = verified_facts[field_name]
                if not _facts_match_exact(expected_value, claimed_value):
                    mismatched_fields[field_name] = FieldMismatch(
                        expected=expected_value,
                        claimed=_coerce_scalar_for_report(claimed_value),
                        reason="value_mismatch",
                    )

        if mismatched_fields:
            return CitationVerificationResult(
                rule_ref=view.rule_ref,
                status=EvidenceVerificationStatus.CITATION_MISMATCH,
                exists=True,
                mismatched_fields=mismatched_fields,
                verified_facts=verified_facts,
                detail=(
                    f"Citation parameter mismatch on '{view.rule_ref}': "
                    f"{', '.join(sorted(mismatched_fields))}"
                ),
            )

        return CitationVerificationResult(
            rule_ref=view.rule_ref,
            status=EvidenceVerificationStatus.VERIFIED,
            exists=True,
            mismatched_fields={},
            verified_facts=verified_facts,
            detail=f"Verified ComplianceRule '{view.rule_ref}'",
        )

    async def get_city_parameters(self, city_code: str) -> CityParametersSummary | None:
        """Method 3b: Return authoritative active municipal labor parameters for SH / SZ."""
        try:
            normalized = normalize_jurisdiction(city_code)
        except ValueError:
            return None
        if normalized not in ("SH", "SZ"):
            return None

        city_key = normalized
        stmt = (
            select(ComplianceRuleRecord)
            .where(
                ComplianceRuleRecord.is_active.is_(True),
                ComplianceRuleRecord.jurisdiction == city_key,
            )
            .order_by(ComplianceRuleRecord.rule_code.asc(), ComplianceRuleRecord.version.asc())
        )
        records = list((await self._session.execute(stmt)).scalars().all())
        views = [_record_to_view(record) for record in records]
        rule_set_version = (
            views[0].rule_set_version if views else await self._resolve_rule_set_version()
        )

        merged_params: dict[str, ScalarFactValue] = {}
        for view in views:
            for key, value in view.numeric_params.items():
                merged_params[key] = value

        return CityParametersSummary(
            city_code=city_key,
            city_name=SUPPORTED_CITIES[city_key],
            rule_set_version=rule_set_version,
            parameters=merged_params,
            rule_refs=[view.rule_ref for view in views],
            rules=views,
        )

    async def list_active_rules(
        self,
        *,
        city_code: str | None = None,
        category: str | None = None,
        include_national: bool = False,
    ) -> tuple[list[ComplianceRuleView], dict[str, CityParametersSummary], str, str | None]:
        """Read-only catalog listing for the version library API endpoint."""
        rule_set_version = await self._resolve_rule_set_version()
        normalized_city: SupportedJurisdiction | None = None
        if city_code is not None and city_code.strip():
            try:
                normalized_city = normalize_jurisdiction(city_code)
            except ValueError:
                return [], {}, rule_set_version, "unsupported_jurisdiction"

        stmt = select(ComplianceRuleRecord).where(ComplianceRuleRecord.is_active.is_(True))
        if category is not None and category.strip():
            stmt = stmt.where(ComplianceRuleRecord.category == category.strip())

        if normalized_city == "national":
            stmt = stmt.where(ComplianceRuleRecord.jurisdiction == "national")
        elif normalized_city in ("SH", "SZ"):
            if include_national:
                stmt = stmt.where(
                    ComplianceRuleRecord.jurisdiction.in_(["national", normalized_city])
                )
            else:
                stmt = stmt.where(ComplianceRuleRecord.jurisdiction == normalized_city)

        stmt = stmt.order_by(
            ComplianceRuleRecord.jurisdiction.asc(),
            ComplianceRuleRecord.rule_code.asc(),
            ComplianceRuleRecord.version.asc(),
        )
        records = list((await self._session.execute(stmt)).scalars().all())
        views = [_record_to_view(record) for record in records]
        if views:
            rule_set_version = views[0].rule_set_version

        city_summaries: dict[str, CityParametersSummary] = {}
        target_cities: list[str]
        if normalized_city in ("SH", "SZ"):
            target_cities = [normalized_city]
        elif normalized_city == "national":
            target_cities = []
        else:
            target_cities = list(SUPPORTED_CITIES.keys())

        for code in target_cities:
            summary = await self.get_city_parameters(code)
            if summary is not None:
                city_summaries[code] = summary

        return views, city_summaries, rule_set_version, None
