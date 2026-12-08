"""Behavior tests for Demo Sandbox Seed & dual-gated POST /api/v1/sandbox/reset."""

from __future__ import annotations

import os
from datetime import date

import httpx
import psycopg
import pytest
from pydantic import SecretStr

from wings.api.app import create_app
from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.api.config import AppSettings
from wings.api.probes import ReadinessCheckResult, ReadinessReport
from wings.domain_ledger import DEMO_SCENARIOS

DEFAULT_EVAL_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_eval"
)


class _HealthyProbe:
    async def check(self) -> ReadinessReport:
        return ReadinessReport(
            ready=True,
            checks={"database": ReadinessCheckResult(ok=True, detail="ok")},
        )


def _get_eval_db_url() -> str:
    return (
        os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("WINGS_EVAL_DATABASE_URL")
        or DEFAULT_EVAL_DB_URL
    )


def _postgres_reachable(db_url: str) -> bool:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
        return True
    except Exception:
        return False


@pytest.mark.parametrize(
    ("app_env", "allow_reset", "token"),
    [
        ("local", False, None),
        ("demo", False, "demo-secret"),
        ("staging", True, "staging-secret"),
        ("production", True, "prod-secret"),
        ("production", False, "prod-secret"),
    ],
)
async def test_sandbox_reset_returns_403_unless_dual_gate_passes(
    app_env: str,
    allow_reset: bool,
    token: str | None,
) -> None:
    settings = AppSettings(
        app_env=app_env,  # type: ignore[arg-type]
        allow_sandbox_reset=allow_reset,
        demo_access_token=SecretStr(token) if token else None,
        frontend_dist_dir=None,
    )
    app = create_app(settings, readiness_probe=_HealthyProbe())
    headers = {"Authorization": f"Bearer {token}"} if token else {}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.post("/api/v1/sandbox/reset", headers=headers)

    assert resp.status_code == 403
    assert "Sandbox reset is disabled" in resp.json()["detail"]


async def test_sandbox_reset_in_demo_env_still_enforces_access_token() -> None:
    settings = AppSettings(
        app_env="demo",
        allow_sandbox_reset=True,
        demo_access_token=SecretStr("demo-token-42"),
        frontend_dist_dir=None,
    )
    app = create_app(settings, readiness_probe=_HealthyProbe())

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        unauth = await client.post("/api/v1/sandbox/reset")

    assert unauth.status_code == 401


async def test_sandbox_reset_idempotently_seeds_10_scenarios_and_preserves_other_tables() -> None:
    db_url = _get_eval_db_url()
    if not _postgres_reachable(db_url):
        pytest.skip("PostgreSQL eval database not reachable in current environment")

    run_serialized_migrations(db_url)
    sync_dsn = to_sync_psycopg_dsn(db_url)

    # Plant sentinel rows in `public.compliance_rules` (only if table doesn't exist yet, create
    # temporary sentinel) and in `langgraph._t2_sandbox_sentinel` to prove reset never touches them.
    created_temp_compliance_rules = False
    with psycopg.connect(sync_dsn, autocommit=True) as conn:
        conn.execute("CREATE SCHEMA IF NOT EXISTS langgraph")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS langgraph._t2_sandbox_sentinel (id TEXT PRIMARY KEY)"
        )
        conn.execute(
            "INSERT INTO langgraph._t2_sandbox_sentinel (id) VALUES ('keep-me') "
            "ON CONFLICT (id) DO NOTHING"
        )
        exists = conn.execute(
            """
            SELECT 1 FROM information_schema.tables
            WHERE table_schema = 'public' AND table_name = 'compliance_rules'
            """
        ).fetchone()
        if exists is None:
            created_temp_compliance_rules = True
            conn.execute(
                "CREATE TABLE public.compliance_rules "
                "(rule_key TEXT PRIMARY KEY, body TEXT NOT NULL)"
            )
            conn.execute(
                "INSERT INTO public.compliance_rules (rule_key, body) "
                "VALUES ('CN_TEST@v1', 'baseline')"
            )

    try:
        settings = AppSettings(
            app_env="demo",
            allow_sandbox_reset=True,
            demo_access_token=SecretStr("demo-token-42"),
            database_url=db_url,
            frontend_dist_dir=None,
        )
        app = create_app(settings, readiness_probe=_HealthyProbe())
        headers = {"Authorization": "Bearer demo-token-42"}

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            first = await client.post("/api/v1/sandbox/reset", headers=headers)
            second = await client.post("/api/v1/sandbox/reset", headers=headers)

        assert first.status_code == 200
        assert second.status_code == 200

        body1 = first.json()
        body2 = second.json()
        assert body1 == body2
        assert body1["status"] == "reset_completed"
        assert body1["anchor_date"] == date(2026, 4, 15).isoformat()
        assert body1["counts"]["clients"] == 2
        assert body1["counts"]["sites"] == 4
        assert 10 <= body1["counts"]["workers"] <= 15
        assert body1["counts"]["shift_records"] >= 10
        assert body1["counts"]["payout_items"] >= 8
        assert body1["counts"]["settlement_batches"] >= 3
        assert body1["counts"]["client_employee_directory"] >= 3
        assert body1["scenario_count"] == 10
        assert len(body1["scenario_codes"]) == 10

        # Verify database contents directly on real Postgres
        with psycopg.connect(sync_dsn) as conn:
            clients = {
                row[0]: row[1]
                for row in conn.execute("SELECT client_code, city_code FROM public.clients")
            }
            assert clients == {"Client-SH": "SH", "Client-SZ": "SZ"}

            # Verify reserved synthetic PII prefixes for all workers
            workers = conn.execute(
                "SELECT worker_code, mobile_phone, bank_card_no, id_card_no FROM public.workers"
            ).fetchall()
            assert len(workers) == body1["counts"]["workers"]
            for _code, phone, bank_card, id_card in workers:
                assert phone.startswith("1380000") and len(phone) == 11
                assert bank_card.startswith("622202000000") and len(bank_card) == 16
                assert len(id_card) == 18

            # Sentinel tables must remain completely untouched
            lg_row = conn.execute(
                "SELECT id FROM langgraph._t2_sandbox_sentinel WHERE id = 'keep-me'"
            ).fetchone()
            assert lg_row is not None and lg_row[0] == "keep-me"

            if created_temp_compliance_rules:
                cr_row = conn.execute(
                    "SELECT rule_key FROM public.compliance_rules WHERE rule_key = 'CN_TEST@v1'"
                ).fetchone()
                assert cr_row is not None and cr_row[0] == "CN_TEST@v1"

            # Verify 10 preset scenarios (4 C attendance/payout, 3 C high-risk, 3 B compliance)
            # all reference real seeded master/fact records.
            assert sum(1 for s in DEMO_SCENARIOS if s.category == "c_attendance_payout") == 4
            assert sum(1 for s in DEMO_SCENARIOS if s.category == "c_high_risk_adversarial") == 3
            assert sum(1 for s in DEMO_SCENARIOS if s.category == "b_compliance_review") == 3

            worker_codes = {
                row[0] for row in conn.execute("SELECT worker_code FROM public.workers")
            }
            site_codes = {row[0] for row in conn.execute("SELECT site_code FROM public.sites")}
            batch_codes = {
                row[0] for row in conn.execute("SELECT batch_code FROM public.settlement_batches")
            }
            for scenario in DEMO_SCENARIOS:
                assert scenario.client_code in clients
                if scenario.worker_code is not None:
                    assert scenario.worker_code in worker_codes
                if scenario.site_code is not None:
                    assert scenario.site_code in site_codes
                if scenario.settlement_batch_code is not None:
                    assert scenario.settlement_batch_code in batch_codes
    finally:
        with psycopg.connect(sync_dsn, autocommit=True) as conn:
            conn.execute("DROP TABLE IF EXISTS langgraph._t2_sandbox_sentinel")
            if created_temp_compliance_rules:
                conn.execute("DROP TABLE IF EXISTS public.compliance_rules")
