"""Idempotent startup and test synchronization of Git-versioned ComplianceRules to PostgreSQL."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from wings.compliance_knowledge.loader import load_compliance_rule_catalog
from wings.compliance_knowledge.models import ComplianceRuleRecord
from wings.compliance_knowledge.schemas import ComplianceRuleSpec, SyncResult


def _spec_to_columns(spec: ComplianceRuleSpec, rule_set_version: str) -> dict[str, Any]:
    return {
        "jurisdiction": spec.jurisdiction,
        "category": spec.category.value,
        "min_risk_level": spec.min_risk_level.value,
        "title": spec.title,
        "citation_title": spec.citation_title,
        "summary": spec.summary,
        "rewrite_guidance": spec.rewrite_guidance,
        "match_patterns": spec.match_patterns.model_dump(mode="json"),
        "search_keywords": list(spec.search_keywords),
        "synonyms": list(spec.synonyms),
        "numeric_params": dict(spec.numeric_params),
        "searchable_text": spec.build_searchable_text(),
        "effective_from": spec.effective_from,
        "effective_to": spec.effective_to,
        "is_active": True,
        "rule_set_version": rule_set_version,
    }


def _record_differs(record: ComplianceRuleRecord, target: dict[str, Any]) -> bool:
    return any(getattr(record, field_name) != desired for field_name, desired in target.items())


async def sync_compliance_rules(
    session: AsyncSession,
    *,
    config_dir: Path | None = None,
) -> SyncResult:
    """Idempotently synchronize Git-versioned ComplianceRule catalog into public.compliance_rules.

    Existing `(rule_code, version)` rows are updated only when content changes; previously active
    versions removed from the catalog are deactivated (`is_active = False`) without deletion to
    preserve historical audit trail references.
    """
    catalog = load_compliance_rule_catalog(config_dir)
    existing_rows = list((await session.execute(select(ComplianceRuleRecord))).scalars().all())
    by_key: dict[tuple[str, str], ComplianceRuleRecord] = {
        (row.rule_code, row.version): row for row in existing_rows
    }

    inserted = 0
    updated = 0
    deactivated = 0
    active_keys: set[tuple[str, str]] = set()
    now = datetime.now(tz=UTC)

    for spec in catalog.rules:
        key = (spec.rule_code, spec.version)
        active_keys.add(key)
        target_values = _spec_to_columns(spec, catalog.rule_set_version)

        existing = by_key.get(key)
        if existing is None:
            session.add(
                ComplianceRuleRecord(
                    rule_code=spec.rule_code,
                    version=spec.version,
                    **target_values,
                )
            )
            inserted += 1
        elif _record_differs(existing, target_values):
            for field_name, desired in target_values.items():
                setattr(existing, field_name, desired)
            existing.updated_at = now
            updated += 1

    for key, existing in by_key.items():
        if key not in active_keys and existing.is_active:
            existing.is_active = False
            existing.updated_at = now
            deactivated += 1

    await session.flush()

    return SyncResult(
        rule_set_version=catalog.rule_set_version,
        total_loaded=len(catalog.rules),
        inserted=inserted,
        updated=updated,
        deactivated=deactivated,
    )


def sync_compliance_rules_sync(
    database_url: str,
    *,
    config_dir: Path | None = None,
) -> SyncResult:
    """Synchronous startup helper for bootstrap entrypoint (runs under Alembic advisory lock)."""
    catalog = load_compliance_rule_catalog(config_dir)
    engine = create_engine(database_url, pool_pre_ping=True)
    try:
        with Session(engine) as session:
            existing_rows = list(session.execute(select(ComplianceRuleRecord)).scalars().all())
            by_key: dict[tuple[str, str], ComplianceRuleRecord] = {
                (row.rule_code, row.version): row for row in existing_rows
            }

            inserted = 0
            updated = 0
            deactivated = 0
            active_keys: set[tuple[str, str]] = set()
            now = datetime.now(tz=UTC)

            for spec in catalog.rules:
                key = (spec.rule_code, spec.version)
                active_keys.add(key)
                target_values = _spec_to_columns(spec, catalog.rule_set_version)

                existing = by_key.get(key)
                if existing is None:
                    session.add(
                        ComplianceRuleRecord(
                            rule_code=spec.rule_code,
                            version=spec.version,
                            **target_values,
                        )
                    )
                    inserted += 1
                elif _record_differs(existing, target_values):
                    for field_name, desired in target_values.items():
                        setattr(existing, field_name, desired)
                    existing.updated_at = now
                    updated += 1

            for key, existing in by_key.items():
                if key not in active_keys and existing.is_active:
                    existing.is_active = False
                    existing.updated_at = now
                    deactivated += 1

            session.commit()

            return SyncResult(
                rule_set_version=catalog.rule_set_version,
                total_loaded=len(catalog.rules),
                inserted=inserted,
                updated=updated,
                deactivated=deactivated,
            )
    finally:
        engine.dispose()
