"""compliance_knowledge 与 domain_ledger 统一 ToolSpec 注册测试。"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from dataclasses import replace
from pathlib import Path

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.compliance_knowledge import sync_compliance_rules
from wings.domain_ledger import register_domain_ledger_tools
from wings.platform.agent_runtime import (
    CallerTrustScope,
    PolicyDecision,
    ToolExecutionContext,
    ToolPolicyGate,
    ToolRegistry,
    ToolSideEffect,
    register_compliance_knowledge_tools,
)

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
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            await sync_compliance_rules(session, config_dir=CONFIG_DIR)
            await session.commit()
        async with factory() as session:
            yield session
            await session.rollback()
    finally:
        await engine.dispose()


def _build_full_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_compliance_knowledge_tools(registry)
    register_domain_ledger_tools(registry)
    return registry


def test_unified_registry_projects_distinct_schemas_per_trust_scope() -> None:
    registry = _build_full_registry()
    all_names = {spec.name for spec in registry.list_specs()}
    assert len(all_names) == 16
    assert all_names == {
        "search_compliance_rules",
        "get_worker_shift_attendance",
        "get_worker_payout_breakdown",
        "get_worker_engagement_summary",
        "get_settlement_batch_audit",
        "get_client_compliance_profile",
        "search_workers_read_only",
        "get_worker_recent_shifts_and_payouts",
        "get_settlement_batch_summary",
        "get_high_risk_pending_overview",
        "correct_shift_record",
        "adjust_payout_item",
        "requeue_failed_payout",
        "decide_settlement_batch",
        "update_client_compliance_profile",
        "reverse_ledger_adjustment",
    }

    ticket_defs = registry.export_tool_definitions(
        scope=CallerTrustScope.SYSTEM_PIPELINE,
        tags=frozenset({"ticket"}),
    )
    ticket_by_name = {d.name: d for d in ticket_defs}
    assert set(ticket_by_name.keys()) == {
        "search_compliance_rules",
        "get_worker_shift_attendance",
        "get_worker_payout_breakdown",
        "get_worker_engagement_summary",
    }
    for worker_tool in (
        "get_worker_shift_attendance",
        "get_worker_payout_breakdown",
        "get_worker_engagement_summary",
    ):
        schema = ticket_by_name[worker_tool].parameters_schema
        assert "worker_id" not in schema.get("properties", {})
        assert "worker_id" not in schema.get("required", [])

    cr_defs = registry.export_tool_definitions(
        scope=CallerTrustScope.SYSTEM_PIPELINE,
        tags=frozenset({"compliance_review"}),
    )
    cr_by_name = {d.name: d for d in cr_defs}
    assert set(cr_by_name.keys()) == {
        "search_compliance_rules",
        "get_settlement_batch_audit",
        "get_client_compliance_profile",
    }
    for client_tool in ("get_settlement_batch_audit", "get_client_compliance_profile"):
        schema = cr_by_name[client_tool].parameters_schema
        assert "client_id" not in schema.get("properties", {})
        assert "client_id" not in schema.get("required", [])

    copilot_defs = registry.export_tool_definitions(
        scope=CallerTrustScope.INTERNAL_STAFF,
        tags=frozenset({"copilot"}),
    )
    copilot_by_name = {d.name: d for d in copilot_defs}
    assert len(copilot_by_name) == 10
    assert (
        "worker_id"
        in copilot_by_name["get_worker_shift_attendance"].parameters_schema["properties"]
    )
    assert (
        "client_id"
        in copilot_by_name["get_settlement_batch_audit"].parameters_schema["properties"]
    )


async def test_unified_compliance_tool_executes_against_real_postgres(
    db_session: AsyncSession,
) -> None:
    registry = _build_full_registry()
    gate = ToolPolicyGate(registry)
    ctx = ToolExecutionContext(
        trust_scope=CallerTrustScope.SYSTEM_PIPELINE,
        worker_id="WK-ANY",
    )

    verdict, result = await gate.invoke(
        tool_name="search_compliance_rules",
        ctx=ctx,
        session=db_session,
        raw_arguments={"query": "加班", "city_code": "SH"},
    )
    assert verdict.decision == PolicyDecision.AUTO_ALLOW
    assert result is not None
    assert result.ok is True
    assert result.evidence_items
    assert all(item.record_id for item in result.evidence_items)


@pytest.mark.parametrize(
    ("scope", "tool_name", "subject_field", "subject_id", "arguments"),
    [
        (
            CallerTrustScope.EXTERNAL_WORKER,
            "get_worker_shift_attendance",
            "worker_id",
            "WK-TRUSTED",
            {"date_from": "2026-03-01", "date_to": "2026-03-07"},
        ),
        (
            CallerTrustScope.EXTERNAL_CLIENT,
            "get_client_compliance_profile",
            "client_id",
            "CL-TRUSTED",
            {},
        ),
    ],
)
async def test_external_tool_declarations_bind_subjects_and_allow_reads_only(
    db_session: AsyncSession,
    scope: CallerTrustScope,
    tool_name: str,
    subject_field: str,
    subject_id: str,
    arguments: dict[str, str],
) -> None:
    builtins = _build_full_registry()
    assert builtins.export_tool_definitions(scope=scope) == ()

    registry = ToolRegistry()
    spec = replace(builtins.get(tool_name), allowed_scopes=frozenset({scope}))
    write_spec = replace(
        spec, name="test_controlled_write", side_effect=ToolSideEffect.CONTROLLED_WRITE
    )
    registry.register(spec)
    registry.register(write_spec)
    (definition,) = registry.export_tool_definitions(scope=scope)
    assert definition.name == tool_name
    assert subject_field not in definition.parameters_schema["properties"]
    assert subject_field not in definition.parameters_schema.get("required", [])

    ctx = ToolExecutionContext(
        trust_scope=scope,
        worker_id=subject_id if subject_field == "worker_id" else None,
        client_id=subject_id if subject_field == "client_id" else None,
    )
    args = registry.bind_and_validate_arguments(spec, ctx, {**arguments, subject_field: None})
    assert args.model_dump()[subject_field] == subject_id

    verdict, result = await ToolPolicyGate(registry).invoke(
        tool_name=write_spec.name, ctx=ctx, session=db_session, raw_arguments={}
    )
    assert verdict.decision == PolicyDecision.DENY
    assert result is None
