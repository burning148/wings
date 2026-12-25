"""平台统一后台作业队列（BackgroundJobQueue）集成测试（Spec 1A-T4 / #61）。"""

from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.platform.jobs import (
    BackgroundJob,
    BackgroundJobQueue,
    CpuSubprocessPool,
    PlatformBackgroundJob,
    SingleLeaderPeriodicScheduler,
)
from wings.platform.workspace import (
    StaffThreadState,
    ThreadTitleService,
    WorkThread,
    WorkThreadMessage,
    ensure_default_staff_accounts,
)


def _cpu_worker_probe(value: int) -> tuple[int, int]:
    """运行于受限 CPU 子进程池中的顶层可序列化测试函数。"""
    return os.getpid(), value * value

DEFAULT_TEST_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t4"
)


class _ManualClock:
    """可注入手动推进的 UTC 时钟，避免测试依赖真实 sleep。"""

    def __init__(self, initial: datetime | None = None) -> None:
        self._now = initial or datetime(2026, 4, 1, 10, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> datetime:
        self._now = self._now + timedelta(seconds=seconds)
        return self._now


def _resolve_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_TEST_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")


@pytest_asyncio.fixture
async def jobs_db() -> AsyncIterator[tuple[str, async_sessionmaker[AsyncSession]]]:
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=False)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            await session.execute(delete(PlatformBackgroundJob))
        yield db_url, factory
    finally:
        await engine.dispose()


async def test_migration_creates_platform_background_jobs_table_and_indexes_only_in_public(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """迁移必须在 public Schema 创建作业表与状态/调度/心跳/TTL 索引，不触碰 langgraph。"""
    _, factory = jobs_db
    async with factory() as session:
        table_row = (
            await session.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public' AND table_name = 'platform_background_jobs'"
                )
            )
        ).first()
        assert table_row is not None

        lg_row = (
            await session.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'langgraph' AND table_name = 'platform_background_jobs'"
                )
            )
        ).first()
        assert lg_row is None

        index_rows = (
            await session.execute(
                text(
                    "SELECT indexname FROM pg_indexes "
                    "WHERE schemaname = 'public' AND tablename = 'platform_background_jobs'"
                )
            )
        ).fetchall()
        index_names = {row[0] for row in index_rows}
        assert "ix_platform_background_jobs_pending_claim" in index_names
        assert "ix_platform_background_jobs_running_lease" in index_names
        assert "ix_platform_background_jobs_status_type" in index_names
        assert "ix_platform_background_jobs_heartbeat_at" in index_names
        assert "ix_platform_background_jobs_ttl_completed" in index_names
        assert "ix_platform_background_jobs_ttl_dead_letter" in index_names


async def test_enqueue_idempotency_and_multi_consumer_skip_locked_no_duplicates(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """相同幂等键不重复入队；多消费者并发 SKIP LOCKED 抢占绝不重复领取同一作业。"""
    _, factory = jobs_db
    clock = _ManualClock()
    queue = BackgroundJobQueue(session_factory=factory, clock=clock, lease_seconds=60.0)

    first_id = await queue.enqueue(
        "demo.task",
        {"index": 0},
        idempotency_key="demo.task:unique-0",
    )
    dup_id = await queue.enqueue(
        "demo.task",
        {"index": 999},
        idempotency_key="demo.task:unique-0",
    )
    assert dup_id == first_id

    expected_ids = {first_id}
    for idx in range(1, 20):
        jid = await queue.enqueue("demo.task", {"index": idx})
        expected_ids.add(jid)

    async def _claim_all(worker_id: str) -> list[BackgroundJob]:
        claimed: list[BackgroundJob] = []
        while True:
            batch = await queue.claim_jobs(worker_id=worker_id, batch_size=2)
            if not batch:
                break
            claimed.extend(batch)
            await asyncio.sleep(0)
        return claimed

    results = await asyncio.gather(
        _claim_all("worker-a"),
        _claim_all("worker-b"),
        _claim_all("worker-c"),
        _claim_all("worker-d"),
    )
    all_claimed_ids = [job.id for worker_batch in results for job in worker_batch]
    assert len(all_claimed_ids) == len(expected_ids) == 20
    assert len(set(all_claimed_ids)) == 20
    assert set(all_claimed_ids) == expected_ids

    # 验证重复入队未覆盖原始 payload
    first_job = await queue.get_job(first_id)
    assert first_job is not None
    assert first_job.payload == {"index": 0}
    assert first_job.status == "running"
    assert first_job.attempts == 1


async def test_lease_heartbeat_renewal_fencing_and_expired_takeover(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """心跳续期阻止过期抢占；租约过期后允许其他 Worker 接管且旧 Worker 写回被围栏拒绝。"""
    _, factory = jobs_db
    clock = _ManualClock()
    queue = BackgroundJobQueue(session_factory=factory, clock=clock, lease_seconds=30.0)

    job_id = await queue.enqueue("demo.lease", {"step": 1}, max_attempts=3)
    claimed_1 = await queue.claim_jobs(worker_id="worker-1", batch_size=1)
    assert len(claimed_1) == 1
    job_1 = claimed_1[0]
    assert job_1.attempts == 1
    assert job_1.worker_id == "worker-1"

    # 前进 20s 续约，租约延长至 t+50s
    clock.advance(20)
    renewed = await queue.renew_lease(job_id, worker_id="worker-1", attempts=job_1.attempts)
    assert renewed is True

    # 再前进 20s（总计 t+40s < t+50s），worker-2 不应抢占到
    clock.advance(20)
    assert await queue.claim_jobs(worker_id="worker-2", batch_size=1) == []

    # 再前进 15s（总计 t+55s > t+50s），租约过期，worker-2 自动接管
    clock.advance(15)
    claimed_2 = await queue.claim_jobs(worker_id="worker-2", batch_size=1)
    assert len(claimed_2) == 1
    job_2 = claimed_2[0]
    assert job_2.id == job_id
    assert job_2.worker_id == "worker-2"
    assert job_2.attempts == 2

    # 僵尸 worker-1 的续约与完成写回必须被围栏拒绝
    assert await queue.renew_lease(job_id, worker_id="worker-1", attempts=job_1.attempts) is False
    assert (
        await queue.mark_completed(job_id, worker_id="worker-1", attempts=job_1.attempts) is False
    )

    # 合法持有者 worker-2 成功完成
    assert await queue.mark_completed(job_id, worker_id="worker-2", attempts=job_2.attempts) is True
    done_job = await queue.get_job(job_id)
    assert done_job is not None
    assert done_job.status == "completed"
    assert done_job.completed_at == clock()


async def test_exponential_backoff_retry_and_dead_letter_hook_with_alert_log(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """失败按指数退避延迟重试（默认 3 次），超限转 dead_letter 触发回调并记录告警日志。"""
    _, factory = jobs_db
    clock = _ManualClock()
    queue = BackgroundJobQueue(
        session_factory=factory,
        clock=clock,
        lease_seconds=30.0,
        default_max_attempts=3,
        backoff_base_seconds=5.0,
        backoff_max_seconds=30.0,
    )

    typed_events: list[tuple[str, str]] = []
    global_events: list[str] = []

    async def _typed_hook(event: object) -> None:
        from wings.platform.jobs import DeadLetterEvent

        assert isinstance(event, DeadLetterEvent)
        typed_events.append((event.job.id, event.error))

    def _global_hook(event: object) -> None:
        from wings.platform.jobs import DeadLetterEvent

        assert isinstance(event, DeadLetterEvent)
        global_events.append(event.job.id)

    queue.register_dead_letter_hook(_typed_hook, job_type="demo.flaky")
    queue.register_dead_letter_hook(_global_hook)

    async def _always_fail(_job: BackgroundJob) -> None:
        raise RuntimeError("transient upstream failure")

    queue.register_handler("demo.flaky", _always_fail)

    job_id = await queue.enqueue("demo.flaky", {"k": "v"})

    # 第 1 次执行失败 → 退避 5s
    assert await queue.run_once(worker_id="worker-r") == 1
    after_1 = await queue.get_job(job_id)
    assert after_1 is not None
    assert after_1.status == "pending"
    assert after_1.attempts == 1
    assert after_1.last_error is not None and "transient upstream failure" in after_1.last_error
    assert after_1.available_at == clock() + timedelta(seconds=5)

    # 4s 后未到期，不应被抢占
    clock.advance(4)
    assert await queue.run_once(worker_id="worker-r") == 0

    # 再推进 1s（总计 5s），第 2 次执行失败 → 退避 10s
    clock.advance(1)
    assert await queue.run_once(worker_id="worker-r") == 1
    after_2 = await queue.get_job(job_id)
    assert after_2 is not None
    assert after_2.status == "pending"
    assert after_2.attempts == 2
    assert after_2.available_at == clock() + timedelta(seconds=10)

    # 9s 后仍未到期
    clock.advance(9)
    assert await queue.run_once(worker_id="worker-r") == 0

    # 再推进 1s（总计 10s），第 3 次执行失败 → 转入 dead_letter 并触发回调与日志告警
    clock.advance(1)
    with caplog.at_level("ERROR", logger="wings.platform.jobs.queue"):
        assert await queue.run_once(worker_id="worker-r") == 1

    final = await queue.get_job(job_id)
    assert final is not None
    assert final.status == "dead_letter"
    assert final.attempts == 3
    assert final.dead_lettered_at == clock()
    assert len(typed_events) == 1
    assert typed_events[0][0] == job_id
    assert "transient upstream failure" in typed_events[0][1]
    assert global_events == [job_id]
    assert any("dead_letter" in rec.message for rec in caplog.records)


async def test_expired_lease_at_max_attempts_transitions_directly_to_dead_letter(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """最后一次尝试中消费端崩溃导致租约过期时，不得第 4 次运行，而是直接转入死信并触发回调。"""
    _, factory = jobs_db
    clock = _ManualClock()
    queue = BackgroundJobQueue(session_factory=factory, clock=clock, lease_seconds=10.0)
    dead_ids: list[str] = []
    queue.register_dead_letter_hook(lambda evt: dead_ids.append(evt.job.id))

    job_id = await queue.enqueue("demo.crash", {}, max_attempts=1)
    claimed = await queue.claim_jobs(worker_id="worker-crash", batch_size=1)
    assert len(claimed) == 1 and claimed[0].attempts == 1

    # 消费端无心跳直至租约过期
    clock.advance(11)
    assert await queue.claim_jobs(worker_id="worker-healthy", batch_size=1) == []

    dead_job = await queue.get_job(job_id)
    assert dead_job is not None
    assert dead_job.status == "dead_letter"
    assert dead_job.attempts == 1
    assert dead_ids == [job_id]


async def test_single_leader_periodic_scheduler_prevents_duplicate_execution_and_fails_over(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """多调度器并发竞争 PostgreSQL 咨询锁时仅单一主节点触发执行；主节点退出后备节点接管。"""
    db_url, _ = jobs_db
    test_lock_id = 7_914_623_099
    clock = _ManualClock()
    executions: list[tuple[str, datetime]] = []

    scheduler_a = SingleLeaderPeriodicScheduler(
        database_url=db_url,
        lock_id=test_lock_id,
        clock=clock,
        poll_interval_seconds=0.1,
    )
    scheduler_b = SingleLeaderPeriodicScheduler(
        database_url=db_url,
        lock_id=test_lock_id,
        clock=clock,
        poll_interval_seconds=0.1,
    )

    async def _tick(node_name: str) -> None:
        executions.append((node_name, clock()))

    scheduler_a.register(
        "orphan_sweep",
        interval_seconds=60.0,
        handler=lambda: _tick("node-a"),
        run_immediately=True,
    )
    scheduler_b.register(
        "orphan_sweep",
        interval_seconds=60.0,
        handler=lambda: _tick("node-b"),
        run_immediately=True,
    )

    try:
        # 两个节点并发 tick：仅单一节点获得咨询锁并执行
        results = await asyncio.gather(scheduler_a.run_once(), scheduler_b.run_once())
        assert sorted(results) == [False, True]
        assert len(executions) == 1
        leader_name = executions[0][0]
        leader = scheduler_a if leader_name == "node-a" else scheduler_b
        standby = scheduler_b if leader_name == "node-a" else scheduler_a

        assert leader.is_leader is True
        assert standby.is_leader is False

        # 未满间隔 60s 前再次 tick 不重复执行
        clock.advance(30)
        assert await leader.run_once() is True
        assert await standby.run_once() is False
        assert len(executions) == 1

        # 达到间隔后仅主节点再次执行
        clock.advance(30)
        assert await standby.run_once() is False
        assert await leader.run_once() is True
        assert len(executions) == 2
        assert executions[1][0] == leader_name

        # 主节点停止并释放咨询锁后，备节点可成功接管成为主节点
        await leader.stop()
        assert leader.is_leader is False
        assert await standby.run_once() is True
        assert standby.is_leader is True
        assert len(executions) == 3
        assert executions[2][0] != leader_name
    finally:
        await scheduler_a.stop()
        await scheduler_b.stop()


async def test_cpu_subprocess_pool_runs_work_in_isolated_process() -> None:
    """受限 CPU 子进程池必须在独立 OS 进程中执行计算，不阻塞 asyncio 主事件循环。"""
    pool = CpuSubprocessPool(max_workers=2)
    try:
        child_results = await asyncio.gather(
            pool.run(_cpu_worker_probe, 7),
            pool.run(_cpu_worker_probe, 9),
        )
        parent_pid = os.getpid()
        assert {value for _, value in child_results} == {49, 81}
        assert all(pid != parent_pid for pid, _ in child_results)
    finally:
        await pool.aclose()


async def test_thread_title_service_enqueues_redacted_job_and_respects_rename_lock(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """标题提炼迁入 BackgroundJobQueue：入队前脱敏、幂等去重、手动改名锁定绝不覆盖。"""
    _, factory = jobs_db
    now = datetime.now(UTC)
    raw_phone = "13812345678"
    raw_id_card = "440301199001011234"
    async with factory() as session, session.begin():
        await ensure_default_staff_accounts(session)
        await session.execute(delete(StaffThreadState))
        await session.execute(delete(WorkThreadMessage))
        await session.execute(delete(WorkThread))
        session.add_all(
            [
                WorkThread(
                    id="WT-job-title-01",
                    category="Copilot",
                    entity_type=None,
                    entity_id=None,
                    owner_staff_id="STAFF-CS-001",
                    assigned_role="CaseSpecialist",
                    title="初始占位标题一",
                    subtitle="测试",
                    status="chatting",
                    risk_level="neutral",
                    created_at=now,
                    updated_at=now,
                ),
                WorkThread(
                    id="WT-job-title-locked",
                    category="Copilot",
                    entity_type=None,
                    entity_id=None,
                    owner_staff_id="STAFF-CS-001",
                    assigned_role="CaseSpecialist",
                    title="初始占位标题二",
                    subtitle="测试",
                    status="chatting",
                    risk_level="neutral",
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        await session.flush()
        session.add(
            StaffThreadState(
                id="STS-lock-01",
                staff_id="STAFF-CS-001",
                thread_id="WT-job-title-locked",
                custom_title="员工手动锁定标题",
                title_locked=True,
                created_at=now,
                updated_at=now,
            )
        )

    from wings.model_gateway import GatewayRequest, ModelTier
    from wings.platform.workspace.title_service import JOB_TYPE_AUTO_TITLE

    invoked_prompts: list[str] = []

    class _FakeTitleGateway:
        async def invoke(self, request: GatewayRequest) -> object:
            assert request.tier == ModelTier.FAST
            invoked_prompts.append("\n".join(m.content for m in request.messages))

            class _Resp:
                content = "灵活用工招聘风险预审"

            return _Resp()

    class _FakeDeps:
        model_gateway = _FakeTitleGateway()

    queue = BackgroundJobQueue(session_factory=factory)
    service = ThreadTitleService(
        session_factory=factory,
        get_workflow_deps=lambda: _FakeDeps(),  # type: ignore[arg-type,return-value]
        job_queue=queue,
    )
    service.register_handler(queue)

    # 同一会话重复入队必须幂等去重
    job_id_1 = await service.enqueue_auto_title(
        thread_id="WT-job-title-01",
        owner_staff_id="STAFF-CS-001",
        first_user_message=f"请帮我审核招聘启事，联系{raw_phone}，证件{raw_id_card}",
    )
    job_id_1_dup = await service.enqueue_auto_title(
        thread_id="WT-job-title-01",
        owner_staff_id="STAFF-CS-001",
        first_user_message="重复触发文本不应覆盖",
    )
    assert job_id_1 is not None
    assert job_id_1_dup == job_id_1

    # 持久化 payload 中严禁出现原始 PII
    stored_job = await queue.get_job(job_id_1)
    assert stored_job is not None
    assert stored_job.job_type == JOB_TYPE_AUTO_TITLE
    payload_text = str(stored_job.payload)
    assert raw_phone not in payload_text
    assert raw_id_card not in payload_text

    # 锁定会话也入队，随后由队列消费验证绝不覆盖锁定标题
    job_id_locked = await service.enqueue_auto_title(
        thread_id="WT-job-title-locked",
        owner_staff_id="STAFF-CS-001",
        first_user_message="请帮我核查考勤异常",
    )
    assert job_id_locked is not None

    assert await queue.run_once(worker_id="title-worker", batch_size=2) == 2

    async with factory() as session:
        wt_1 = await session.get(WorkThread, "WT-job-title-01")
        wt_locked = await session.get(WorkThread, "WT-job-title-locked")
        assert wt_1 is not None and wt_1.title == "灵活用工招聘风险预审"
        assert wt_locked is not None and wt_locked.title == "初始占位标题二"

    done_1 = await queue.get_job(job_id_1)
    done_locked = await queue.get_job(job_id_locked)
    assert done_1 is not None and done_1.status == "completed"
    assert done_locked is not None and done_locked.status == "completed"
    assert len(invoked_prompts) == 2
    assert all(raw_phone not in p and raw_id_card not in p for p in invoked_prompts)


def test_app_settings_role_default_and_validation() -> None:
    """AppSettings 默认 APP_ROLE=all，仅允许 all/web/worker 三种角色。"""
    from pydantic import ValidationError

    from wings.api.config import AppSettings

    default_settings = AppSettings(app_env="local", _env_file=None)  # type: ignore[call-arg]
    assert default_settings.app_role == "all"

    for role in ("all", "web", "worker"):
        s = AppSettings(app_env="local", app_role=role, _env_file=None)  # type: ignore[call-arg]
        assert s.app_role == role

    with pytest.raises(ValidationError):
        AppSettings(app_env="local", app_role="invalid", _env_file=None)  # type: ignore[call-arg]


async def test_role_all_runs_web_and_background_worker_and_scheduler_in_lifespan(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """role=all 在生命周期内同时挂载 Web 路由、后台作业消费循环与单活周期调度器。"""
    db_url, _ = jobs_db
    from pathlib import Path

    from wings.api.app import create_app
    from wings.api.config import AppSettings

    settings = AppSettings(
        app_env="local",
        app_role="all",
        database_url=db_url,
        config_dir=Path(__file__).resolve().parents[2] / "config",
        frontend_dist_dir=None,
        use_fake_provider=True,
        job_poll_interval_seconds=0.05,
        scheduler_poll_interval_seconds=0.05,
    )
    app = create_app(settings, validate_gateway_on_startup=False)
    consumed = asyncio.Event()

    async with app.router.lifespan_context(app):
        assert app.state.app_role == "all"
        assert app.state.job_queue is not None
        assert app.state.periodic_scheduler is not None
        assert app.state.cpu_pool is not None

        async def _handler(_job: BackgroundJob) -> None:
            consumed.set()

        app.state.job_queue.register_handler("role.all.ping", _handler)
        job_id = await app.state.job_queue.enqueue("role.all.ping", {"ok": True})
        await asyncio.wait_for(consumed.wait(), timeout=2.0)

        # 短暂等待 mark_completed 事务提交
        snapshot: BackgroundJob | None = None
        for _ in range(40):
            snapshot = await app.state.job_queue.get_job(job_id)
            if snapshot is not None and snapshot.status == "completed":
                break
            await asyncio.sleep(0.02)
        assert snapshot is not None and snapshot.status == "completed"


async def test_role_web_enqueues_jobs_without_running_consumer_or_scheduler(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """role=web 仅提供 Web 与入队能力，绝不启动后台作业消费循环或周期调度器。"""
    db_url, _ = jobs_db
    from pathlib import Path

    from wings.api.app import create_app
    from wings.api.config import AppSettings

    settings = AppSettings(
        app_env="local",
        app_role="web",
        database_url=db_url,
        config_dir=Path(__file__).resolve().parents[2] / "config",
        frontend_dist_dir=None,
        use_fake_provider=True,
        job_poll_interval_seconds=0.05,
        scheduler_poll_interval_seconds=0.05,
    )
    app = create_app(settings, validate_gateway_on_startup=False)
    handler_called = False

    async with app.router.lifespan_context(app):
        assert app.state.app_role == "web"
        assert app.state.job_queue is not None
        assert app.state.periodic_scheduler is None
        assert app.state.cpu_pool is None

        async def _should_not_run(_job: BackgroundJob) -> None:
            nonlocal handler_called
            handler_called = True

        app.state.job_queue.register_handler("role.web.noop", _should_not_run)
        job_id = await app.state.job_queue.enqueue("role.web.noop", {})
        await asyncio.sleep(0.25)

        job = await app.state.job_queue.get_job(job_id)
        assert job is not None
        assert job.status == "pending"
        assert handler_called is False


async def test_role_worker_consumes_jobs_runs_scheduler_and_drains_gracefully(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """role=worker 专职消费后台作业与运行单活周期调度器，并响应优雅停止信号收尾。"""
    db_url, factory = jobs_db
    from pathlib import Path

    from wings.api.config import AppSettings
    from wings.api.worker import run_worker_runtime

    settings = AppSettings(
        app_env="local",
        app_role="worker",
        database_url=db_url,
        config_dir=Path(__file__).resolve().parents[2] / "config",
        frontend_dist_dir=None,
        use_fake_provider=True,
        job_poll_interval_seconds=0.05,
        scheduler_poll_interval_seconds=0.05,
        job_shutdown_grace_seconds=5.0,
    )

    queue = BackgroundJobQueue(session_factory=factory)
    job_id = await queue.enqueue("role.worker.task", {"v": 42})

    job_done = asyncio.Event()
    scheduler_ticked = asyncio.Event()
    stop_event = asyncio.Event()

    def _configure(
        worker_queue: BackgroundJobQueue,
        scheduler: SingleLeaderPeriodicScheduler,
        _cpu_pool: CpuSubprocessPool,
    ) -> None:
        async def _handle(job: BackgroundJob) -> None:
            assert job.payload == {"v": 42}
            job_done.set()

        async def _tick() -> None:
            scheduler_ticked.set()

        worker_queue.register_handler("role.worker.task", _handle)
        scheduler.register(
            "worker_heartbeat_test",
            interval_seconds=60.0,
            handler=_tick,
            run_immediately=True,
        )

    worker_task = asyncio.create_task(
        run_worker_runtime(
            settings,
            stop_event=stop_event,
            configure_runtime=_configure,
            validate_gateway_on_startup=False,
        )
    )
    try:
        await asyncio.wait_for(job_done.wait(), timeout=3.0)
        await asyncio.wait_for(scheduler_ticked.wait(), timeout=3.0)
    finally:
        stop_event.set()
        await asyncio.wait_for(worker_task, timeout=5.0)

    final_job = await queue.get_job(job_id)
    assert final_job is not None
    assert final_job.status == "completed"


def test_bootstrap_main_role_worker_dispatches_without_uvicorn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """bootstrap.main(['--role=worker']) 必须走专职 Worker 入口而不启动 uvicorn Web 服务器。"""
    from wings.api import bootstrap

    called: dict[str, object] = {}

    def _noop(*_args: object, **_kwargs: object) -> None:
        return None

    def _forbid_uvicorn(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("uvicorn must not start")

    monkeypatch.setattr(bootstrap, "run_serialized_migrations", _noop)
    monkeypatch.setattr(bootstrap.uvicorn, "run", _forbid_uvicorn)

    async def _fake_worker_runtime(settings: object) -> None:
        called["app_role"] = getattr(settings, "app_role", None)

    monkeypatch.setattr(bootstrap, "run_worker_runtime", _fake_worker_runtime)

    exit_code = bootstrap.main(["--role=worker"])
    assert exit_code == 0
    assert called["app_role"] == "worker"


async def test_lease_loss_cancels_running_handler_without_overwriting_status(
    jobs_db: tuple[str, async_sessionmaker[AsyncSession]],
) -> None:
    """续租返回 False 时必须立即取消正在执行的 handler，且不覆写作业状态。"""
    _, factory = jobs_db
    clock = _ManualClock()
    queue = BackgroundJobQueue(
        session_factory=factory,
        clock=clock,
        lease_seconds=30.0,
        heartbeat_interval_seconds=0.05,
    )
    cancelled = asyncio.Event()
    started = asyncio.Event()

    async def _slow_handler(_job: object) -> None:
        started.set()
        try:
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            cancelled.set()
            raise

    queue.register_handler("demo.lease_loss", _slow_handler)
    job_id = await queue.enqueue("demo.lease_loss", {"x": 1}, max_attempts=3)
    claimed = await queue.claim_jobs(worker_id="worker-old", batch_size=1)
    assert len(claimed) == 1

    exec_task = asyncio.create_task(
        queue._execute_job(claimed[0], worker_id="worker-old")  # pyright: ignore[reportPrivateUsage]
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)

    # 模拟另一 Worker 抢占了租约，使 worker-old 心跳续租返回 False
    clock.advance(40.0)
    reclaimed = await queue.claim_jobs(worker_id="worker-new", batch_size=1)
    assert len(reclaimed) == 1
    assert reclaimed[0].worker_id == "worker-new"

    await asyncio.wait_for(cancelled.wait(), timeout=2.0)
    await asyncio.wait_for(exec_task, timeout=2.0)

    current = await queue.get_job(job_id)
    assert current is not None
    assert current.status == "running"
    assert current.worker_id == "worker-new"




