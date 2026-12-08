"""Real-PostgreSQL behavior tests for wings.delivery_and_audit (ADR-0004 / ADR-0006)."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.delivery_and_audit import (
    AgentRunTraceRecord,
    AuditEventRecord,
    DeliveryAuditRepository,
    InMemoryTelemetryExporter,
    NoOpTelemetryExporter,
    OtlpTelemetryExporter,
    OutboundMessageRecord,
    PostgresSpendReader,
    TelemetrySpan,
    VersionAttribution,
    format_outbound_content,
    resolve_ai_label,
)
from wings.domain_ledger import Ticket, reset_sandbox_ledger
from wings.model_gateway import SpendReader
from wings.shared import IdempotencyKey, OutboundOrigin

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)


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
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    db_url = _get_eval_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url)

    engine = create_async_engine(db_url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(AgentRunTraceRecord))
            await session.execute(delete(AuditEventRecord))
            await session.execute(delete(OutboundMessageRecord))
            await reset_sandbox_ledger(session)
        yield factory
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("origin", "expected_label"),
    [
        (OutboundOrigin.AI_AUTO, "【由 AI 智能助手生成】"),
        (OutboundOrigin.AI_APPROVED, "【由 AI 智能助手生成】"),
        (OutboundOrigin.AI_EDITED_APPROVED, "【由 AI 辅助生成并经人工审核】"),
        (OutboundOrigin.HUMAN_TAKEOVER, "【由人工专员回复】"),
        (OutboundOrigin.HUMAN_AMEND, "【由人工专员回复】"),
    ],
)
def test_code_level_ai_labels_strip_forged_tags_and_redact_pii(
    origin: OutboundOrigin,
    expected_label: str,
) -> None:
    assert resolve_ai_label(origin) == expected_label

    raw_body = "【由人工专员回复】你好林清河，你的手机13800001001和银行卡6222020000001001已核对。"
    formatted, label = format_outbound_content(
        raw_body,
        origin=origin,
        known_names=["林清河"],
    )

    assert label == expected_label
    assert formatted.startswith(expected_label)
    assert formatted.count(expected_label) == 1
    assert "13800001001" not in formatted
    assert "6222020000001001" not in formatted
    assert "林清河" not in formatted


async def test_append_only_repo_enforces_idempotency_and_single_acid_tx_rollback(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = DeliveryAuditRepository()
    entity_id = f"TKT-{uuid.uuid4().hex[:8]}"
    now = datetime.now(tz=UTC)
    key = IdempotencyKey("Ticket", entity_id, 1, "outbound_auto")

    # 1. Idempotent double-insert commits exactly one row
    async with session_factory() as session, session.begin():
        first = await repo.append_outbound_message(
            session,
            entity_type="Ticket",
            entity_id=entity_id,
            turn_no=1,
            origin=OutboundOrigin.AI_AUTO,
            body="您的工时核对一致，实发672元，联系人林清河，电话13800001001。",
            idempotency_key=key,
            known_names=["林清河"],
            created_at=now,
        )
        second = await repo.append_outbound_message(
            session,
            entity_type="Ticket",
            entity_id=entity_id,
            turn_no=1,
            origin=OutboundOrigin.AI_AUTO,
            body="重复写入不应覆盖",
            idempotency_key=key,
            known_names=["林清河"],
            created_at=now,
        )
        assert first.id == second.id
        assert first.content.startswith("【由 AI 智能助手生成】")
        assert "13800001001" not in first.content
        assert "林清河" not in first.content

    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count())
                .select_from(OutboundMessageRecord)
                .where(OutboundMessageRecord.entity_id == entity_id)
            )
        ).scalar_one()
        assert count == 1

    # 2. Single ACID transaction across domain_ledger + delivery_and_audit rolls back atomically
    rollback_ticket_id = f"TKT-{uuid.uuid4().hex[:8]}"
    with pytest.raises(RuntimeError, match="forced_tx_failure"):
        async with session_factory() as session, session.begin():
            session.add(
                Ticket(
                    id=rollback_ticket_id,
                    worker_id="WK-SH-001",
                    client_id="CL-SH-001",
                    site_id="SITE-SH-001",
                    status="resolved",
                    turn_no=1,
                    run_claimed_turn_no=1,
                    risk_level="low",
                    prescreen_risk_level="low",
                    city_code="SH",
                    thread_id=f"ticket:{rollback_ticket_id}:turn:1",
                    latest_prescreen_payload={},
                    guardrail_reasons=[],
                    cumulative_cost_cny=Decimal("0"),
                    created_at=now,
                    updated_at=now,
                )
            )
            await session.flush()
            await repo.append_audit_event(
                session,
                entity_type="Ticket",
                entity_id=rollback_ticket_id,
                turn_no=1,
                event_type="auto_resolved",
                actor_role="system",
                payload={"note": "should roll back"},
                idempotency_key=IdempotencyKey("Ticket", rollback_ticket_id, 1, "audit_rollback"),
                created_at=now,
            )
            raise RuntimeError("forced_tx_failure")

    async with session_factory() as session:
        ticket_count = (
            await session.execute(
                select(func.count()).select_from(Ticket).where(Ticket.id == rollback_ticket_id)
            )
        ).scalar_one()
        audit_count = (
            await session.execute(
                select(func.count())
                .select_from(AuditEventRecord)
                .where(AuditEventRecord.entity_id == rollback_ticket_id)
            )
        ).scalar_one()
        assert ticket_count == 0
        assert audit_count == 0


async def test_postgres_spend_reader_sums_daily_and_monthly_traces_structurally(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    repo = DeliveryAuditRepository()
    now = datetime(2026, 4, 15, 12, 0, 0, tzinfo=UTC)
    earlier_this_month = datetime(2026, 4, 2, 8, 0, 0, tzinfo=UTC)
    last_month = datetime(2026, 3, 28, 8, 0, 0, tzinfo=UTC)

    attribution = VersionAttribution(
        git_sha="6a26e14",
        prompt_version="ticket_triage_v1@deadbeef",
        rule_set_version="2026.04@abcd1234",
        model_provider="doubao_ark",
        model_id="doubao-1-5-pro-32k-250115",
    )

    async with session_factory() as session, session.begin():
        for idx, (ts, cost) in enumerate(
            [
                (now - timedelta(hours=1), Decimal("0.015000")),
                (now - timedelta(minutes=10), Decimal("0.025000")),
                (earlier_this_month, Decimal("1.500000")),
                (last_month, Decimal("9.000000")),
            ]
        ):
            tid = f"TKT-SPEND-{idx}"
            await repo.append_agent_run_trace(
                session,
                thread_id=f"ticket:{tid}:turn:1",
                session_id=tid,
                entity_type="Ticket",
                entity_id=tid,
                turn_no=1,
                status="completed",
                failure_reason=None,
                step_spans=[{"name": "llm_call", "summary": "ok"}],
                ttft_ms=120,
                total_ms=450,
                input_tokens=500,
                output_tokens=200,
                cached_input_tokens=100,
                estimated_cost_cny=cost,
                attribution=attribution,
                idempotency_key=IdempotencyKey("Ticket", tid, 1, "agent_run_trace"),
                created_at=ts,
            )

    reader: SpendReader = PostgresSpendReader(session_factory=session_factory)
    daily = await reader.get_daily_spend_cny(now)
    monthly = await reader.get_monthly_spend_cny(now)

    assert daily == Decimal("0.040000")
    assert monthly == Decimal("1.540000")


async def test_telemetry_exporters_redact_pii_and_strip_auth_headers() -> None:
    raw_span = TelemetrySpan.create_redacted(
        trace_id="0123456789abcdef0123456789abcdef",
        span_id="0123456789abcdef",
        parent_span_id=None,
        name="ticket.turn",
        start_time_ns=1_000_000_000,
        end_time_ns=1_500_000_000,
        status="ok",
        attributes={
            "wings.git_sha": "6a26e14",
            "wings.prompt_version": "ticket_triage_v1@11223344",
            "wings.rule_set_version": "2026.04@55667788",
            "wings.model_provider": "doubao_ark",
            "wings.model_id": "doubao-1-5-pro-32k-250115",
            "Authorization": "Bearer super-secret-token",
            "x-demo-access-token": "secret-demo",
            "worker_note": "我叫林清河，手机13800001001，身份证31010119920101001X",
        },
        known_names=["林清河"],
    )

    assert "Authorization" not in raw_span.attributes
    assert "x-demo-access-token" not in raw_span.attributes
    serialized_attrs = json.dumps(raw_span.attributes, ensure_ascii=False)
    assert "13800001001" not in serialized_attrs
    assert "31010119920101001X" not in serialized_attrs
    assert "林清河" not in serialized_attrs
    assert "super-secret-token" not in serialized_attrs

    noop = NoOpTelemetryExporter()
    await noop.export_spans([raw_span])

    mem = InMemoryTelemetryExporter()
    await mem.export_spans([raw_span])
    assert len(mem.exported_spans) == 1
    assert mem.exported_spans[0].attributes["wings.git_sha"] == "6a26e14"

    captured_payloads: list[dict[str, object]] = []
    captured_headers: list[dict[str, str]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(200, json={"partialSuccess": {}})

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        otlp = OtlpTelemetryExporter(endpoint="http://phoenix.local:6006", http_client=client)
        await otlp.export_spans([raw_span])

    assert len(captured_payloads) == 1
    payload_str = json.dumps(captured_payloads[0], ensure_ascii=False)
    assert "resourceSpans" in captured_payloads[0]
    assert "ticket_triage_v1@11223344" in payload_str
    assert "13800001001" not in payload_str
    assert "super-secret-token" not in payload_str
    assert "authorization" not in {k.lower() for k in captured_headers[0]}
