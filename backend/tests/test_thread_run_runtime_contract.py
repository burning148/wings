"""ThreadRunRuntime 深模块契约测试：双实现（InMemory / Postgres）共享同一套行为断言。"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from wings.api.bootstrap import run_serialized_migrations, to_sync_psycopg_dsn
from wings.platform.workspace.models import ActiveThreadRunRecord, RunStreamEventRecord
from wings.platform.workspace.run_runtime import (
    InMemoryThreadRunRuntime,
    PostgresThreadRunRuntime,
    RunStreamEnvelope,
    ThreadRunHandle,
    ThreadRunRuntime,
)
from wings.shared import (
    AuthorizationError,
    EntityNotFoundError,
    IdempotencyConflictError,
    TooManyRequestsError,
)

DEFAULT_TEST_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t2"
)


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


class _ManualClock:
    def __init__(self, start: datetime | None = None) -> None:
        self.now = start or datetime(2026, 4, 1, 10, 0, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now = self.now + timedelta(seconds=seconds)


@pytest_asyncio.fixture(params=["in_memory", "postgres"])
async def runtime_ctx(
    request: pytest.FixtureRequest,
) -> AsyncIterator[
    tuple[ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str]
]:
    clock = _ManualClock()
    backend: str = request.param
    if backend == "in_memory":
        rt = InMemoryThreadRunRuntime(
            max_concurrent_per_staff=3,
            max_active_sse_per_worker=2,
            reserved_ttl_seconds=30.0,
            delta_flush_interval_seconds=0.2,
            delta_flush_min_chars=128,
            clock=clock,
        )
        await rt.start()
        try:
            yield rt, clock, None, backend
        finally:
            await rt.drain_or_cancel(timeout_seconds=2.0)
            await rt.stop()
        return

    db_url = _resolve_db_url()
    _require_postgres(db_url)
    run_serialized_migrations(db_url, sync_rules=False, seed_staff=False)
    engine = create_async_engine(db_url, poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session, session.begin():
        await session.execute(delete(RunStreamEventRecord))
        await session.execute(delete(ActiveThreadRunRecord))

    rt_pg = PostgresThreadRunRuntime(
        session_factory=factory,
        listen_database_url=db_url,
        worker_id=f"contract-worker-{uuid.uuid4().hex[:6]}",
        max_concurrent_per_staff=3,
        max_active_sse_per_worker=2,
        reserved_ttl_seconds=30.0,
        delta_flush_interval_seconds=0.2,
        delta_flush_min_chars=128,
        heartbeat_interval_seconds=10.0,
        listen_poll_interval_seconds=0.5,
        clock=clock,
    )
    await rt_pg.start()
    try:
        yield rt_pg, clock, factory, backend
    finally:
        await rt_pg.drain_or_cancel(timeout_seconds=2.0)
        await rt_pg.stop()
        await engine.dispose()


async def _collect_envelopes(
    stream: AsyncIterator[RunStreamEnvelope],
    *,
    stop_after_type: str | None = None,
    limit: int = 100,
    timeout: float = 5.0,
) -> list[RunStreamEnvelope]:
    items: list[RunStreamEnvelope] = []
    ait = stream.__aiter__()
    for _ in range(limit):
        try:
            env = await asyncio.wait_for(ait.__anext__(), timeout=timeout)
        except StopAsyncIteration:
            break
        items.append(env)
        if stop_after_type is not None and env.event_type == stop_after_type:
            break
    return items


async def test_reserve_slot_mutex_and_staff_limit(
    runtime_ctx: tuple[
        ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str
    ],
) -> None:
    rt, _clock, _sf, _backend = runtime_ctx
    suffix = uuid.uuid4().hex[:6]
    staff_a = f"STAFF-A-{suffix}"
    staff_b = f"STAFF-B-{suffix}"

    await rt.reserve_slot(thread_id=f"t1-{suffix}", staff_id=staff_a)
    # 同一会话并发冲突 -> 409
    with pytest.raises(IdempotencyConflictError):
        await rt.reserve_slot(thread_id=f"t1-{suffix}", staff_id=staff_a)
    with pytest.raises(IdempotencyConflictError):
        await rt.reserve_slot(thread_id=f"t1-{suffix}", staff_id=staff_b)

    await rt.reserve_slot(thread_id=f"t2-{suffix}", staff_id=staff_a)
    await rt.reserve_slot(thread_id=f"t3-{suffix}", staff_id=staff_a)
    # 第 4 个并发会话超出单员工上限 3 -> 429
    with pytest.raises(TooManyRequestsError):
        await rt.reserve_slot(thread_id=f"t4-{suffix}", staff_id=staff_a)

    # 其他员工账号额度独立不受影响
    await rt.reserve_slot(thread_id=f"tb-{suffix}", staff_id=staff_b)

    # 释放一个槽位后可立即补位
    await rt.release_slot(thread_id=f"t2-{suffix}", staff_id=staff_a)
    await rt.reserve_slot(thread_id=f"t4-{suffix}", staff_id=staff_a)

    # 清理
    for tid in (f"t1-{suffix}", f"t3-{suffix}", f"t4-{suffix}"):
        await rt.release_slot(thread_id=tid, staff_id=staff_a)
    await rt.release_slot(thread_id=f"tb-{suffix}", staff_id=staff_b)


async def test_reserved_slot_expires_after_ttl(
    runtime_ctx: tuple[
        ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str
    ],
) -> None:
    rt, clock, _sf, _backend = runtime_ctx
    suffix = uuid.uuid4().hex[:6]
    staff = f"STAFF-TTL-{suffix}"
    t1 = f"ttl-t1-{suffix}"

    await rt.reserve_slot(thread_id=t1, staff_id=staff)
    # 未超 30s 仍冲突
    clock.advance(29.0)
    with pytest.raises(IdempotencyConflictError):
        await rt.reserve_slot(thread_id=t1, staff_id=staff)

    # 超过 30s 自动过期清理，可重新预占
    clock.advance(2.0)
    await rt.reserve_slot(thread_id=t1, staff_id=staff)
    await rt.release_slot(thread_id=t1, staff_id=staff)


async def test_structured_events_replay_and_disconnect_keeps_run_alive(
    runtime_ctx: tuple[
        ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str
    ],
) -> None:
    rt, _clock, _sf, _backend = runtime_ctx
    suffix = uuid.uuid4().hex[:6]
    thread_id = f"ev-t-{suffix}"
    staff_id = f"STAFF-EV-{suffix}"
    gate = asyncio.Event()

    async def _runner(handle: ThreadRunHandle) -> None:
        await handle.emit_progress("正在核查考勤记录")
        await handle.emit_interrupt({"kind": "approval_needed", "approval_id": "APR-1"})
        await gate.wait()
        await handle.emit_event({"type": "done", "thread": {"id": thread_id}})

    await rt.reserve_slot(thread_id=thread_id, staff_id=staff_id)
    handle, sub1 = await rt.start_run(
        thread_id=thread_id,
        staff_id=staff_id,
        user_message_id=f"WTM-{suffix}",
        coro_factory=_runner,
        initial_event={"type": "thread_created", "thread_id": thread_id, "title": "测试标题"},
    )

    first_batch = await _collect_envelopes(sub1.stream, stop_after_type="interrupt", limit=10)
    assert [e.event_type for e in first_batch] == ["thread_created", "progress", "interrupt"]
    assert [e.seq for e in first_batch] == [1, 2, 3]
    assert all(e.event_id == f"{handle.run_id}:{e.seq}" for e in first_batch)

    # 模拟第一个订阅者断开（不应中止后台运行）
    await sub1.close()
    assert await rt.is_running(thread_id, staff_id=staff_id) is True

    # 第二个订阅者无游标重连，应完整回放已落盘事件并无缝衔接 done
    sub2 = await rt.subscribe(thread_id=thread_id, staff_id=staff_id)
    replayed = await _collect_envelopes(sub2.stream, stop_after_type="interrupt", limit=10)
    assert [e.event_type for e in replayed] == ["thread_created", "progress", "interrupt"]
    assert [e.seq for e in replayed] == [1, 2, 3]

    gate.set()
    tail = await _collect_envelopes(sub2.stream, stop_after_type="done", limit=5)
    assert len(tail) == 1
    assert tail[0].event_type == "done"
    assert tail[0].seq == 4
    await sub2.close()

    await asyncio.wait_for(handle.completed_event.wait(), timeout=5.0)
    assert await rt.is_running(thread_id, staff_id=staff_id) is False

    # T2 阶段保持未活跃时 subscribe 抛出 EntityNotFoundError（T3 会改造为终态 done 直返）
    with pytest.raises(EntityNotFoundError):
        await rt.subscribe(thread_id=thread_id, staff_id=staff_id)


async def test_delta_micro_batch_redaction_and_forced_flush(
    runtime_ctx: tuple[
        ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str
    ],
) -> None:
    rt, _clock, sf, backend = runtime_ctx
    suffix = uuid.uuid4().hex[:6]
    thread_id = f"delta-t-{suffix}"
    staff_id = f"STAFF-DELTA-{suffix}"
    after_short = asyncio.Event()
    proceed_large = asyncio.Event()
    proceed_done = asyncio.Event()

    async def _runner(handle: ThreadRunHandle) -> None:
        # 1) 小段 delta（含敏感手机与人名）不应立即落盘，应等待 200ms 定时刷新
        await handle.emit_delta("请联系王小明13812345678")
        after_short.set()
        await proceed_large.wait()
        # 2) 大段 >= 128 字符 delta 应立即刷盘
        long_text = "班次核查结果正常，建议按日薪发放。" + ("核对无误，" * 30) + "联系13900001111"
        await handle.emit_delta(long_text)
        # 3) 紧跟短 delta 并立即 done，终态前必须强制刷盘
        await proceed_done.wait()
        await handle.emit_delta("尾句13722223333")
        await handle.emit_event({"type": "done", "thread": {"id": thread_id}})

    await rt.reserve_slot(thread_id=thread_id, staff_id=staff_id)
    handle, sub = await rt.start_run(
        thread_id=thread_id,
        staff_id=staff_id,
        user_message_id=f"WTM-D-{suffix}",
        coro_factory=_runner,
        known_names=("王小明",),
    )

    await asyncio.wait_for(after_short.wait(), timeout=5.0)
    # 立即检查：短 delta 尚在微批缓冲中，尚未落盘
    if sf is not None:
        async with sf() as session:
            early_rows = (
                (
                    await session.execute(
                        select(RunStreamEventRecord).where(
                            RunStreamEventRecord.run_id == handle.run_id
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert early_rows == []

    # 等待超过 200ms 定时刷新窗口，应收到已脱敏的首批 delta
    first_delta = await _collect_envelopes(
        sub.stream, stop_after_type="delta", limit=2, timeout=2.0
    )
    assert len(first_delta) == 1
    assert "13812345678" not in first_delta[0].payload["text"]
    assert "王小明" not in first_delta[0].payload["text"]

    # 放行 >= 128 字符大段，应迅速刷盘且不含原始手机号
    proceed_large.set()
    second_delta = await _collect_envelopes(
        sub.stream, stop_after_type="delta", limit=2, timeout=1.0
    )
    assert len(second_delta) == 1
    assert "13900001111" not in second_delta[0].payload["text"]
    assert len(second_delta[0].payload["text"]) >= 128

    # 放行尾句 + done，必须在 done 之前强制刷盘尾句且脱敏
    proceed_done.set()
    tail = await _collect_envelopes(sub.stream, stop_after_type="done", limit=5, timeout=2.0)
    assert [e.event_type for e in tail] == ["delta", "done"]
    assert "13722223333" not in tail[0].payload["text"]
    await sub.close()
    await asyncio.wait_for(handle.completed_event.wait(), timeout=5.0)

    if backend == "postgres" and sf is not None:
        async with sf() as session:
            persisted = (
                (
                    await session.execute(
                        select(RunStreamEventRecord)
                        .where(RunStreamEventRecord.run_id == handle.run_id)
                        .order_by(RunStreamEventRecord.seq.asc())
                    )
                )
                .scalars()
                .all()
            )
            raw_dump = str([r.payload_json for r in persisted])
            assert "13812345678" not in raw_dump
            assert "13900001111" not in raw_dump
            assert "13722223333" not in raw_dump
            assert "王小明" not in raw_dump


async def test_request_stop_owner_check_and_idempotency(
    runtime_ctx: tuple[
        ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str
    ],
) -> None:
    rt, _clock, _sf, _backend = runtime_ctx
    suffix = uuid.uuid4().hex[:6]
    thread_id = f"stop-t-{suffix}"
    owner = f"STAFF-OWN-{suffix}"
    other = f"STAFF-OTH-{suffix}"
    started = asyncio.Event()

    async def _runner(handle: ThreadRunHandle) -> None:
        await handle.emit_delta("已输出部分")
        started.set()
        try:
            await asyncio.sleep(30.0)
        except asyncio.CancelledError:
            assert handle.stop_requested is True
            await asyncio.shield(
                handle.emit_event(
                    {
                        "type": "done",
                        "stopped": True,
                        "finish_reason": "stopped",
                        "partial": handle.redacted_partial_text(),
                    }
                )
            )
            raise

    # 无活跃运行 -> 幂等返回 False
    assert await rt.request_stop(thread_id=thread_id, staff_id=owner) is False

    await rt.reserve_slot(thread_id=thread_id, staff_id=owner)
    handle, sub = await rt.start_run(
        thread_id=thread_id,
        staff_id=owner,
        user_message_id=f"WTM-S-{suffix}",
        coro_factory=_runner,
    )
    await asyncio.wait_for(started.wait(), timeout=5.0)

    # 非发起人停止 -> 403
    with pytest.raises(AuthorizationError):
        await rt.request_stop(thread_id=thread_id, staff_id=other)

    stopped = await rt.request_stop(thread_id=thread_id, staff_id=owner, timeout_seconds=5.0)
    assert stopped is True
    assert await rt.is_running(thread_id, staff_id=owner) is False

    events = await _collect_envelopes(sub.stream, stop_after_type="done", limit=5, timeout=2.0)
    assert [e.event_type for e in events] == ["delta", "done"]
    assert events[1].payload["stopped"] is True
    assert events[1].payload["partial"] == "已输出部分"
    await sub.close()
    await asyncio.wait_for(handle.completed_event.wait(), timeout=5.0)


async def test_is_running_and_running_thread_ids_scoped_by_staff(
    runtime_ctx: tuple[
        ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str
    ],
) -> None:
    rt, _clock, _sf, _backend = runtime_ctx
    suffix = uuid.uuid4().hex[:6]
    staff_a = f"STAFF-SA-{suffix}"
    staff_b = f"STAFF-SB-{suffix}"
    ta = f"run-a-{suffix}"
    tb = f"run-b-{suffix}"
    gate = asyncio.Event()

    async def _runner(handle: ThreadRunHandle) -> None:
        await gate.wait()
        await handle.emit_event({"type": "done"})

    await rt.reserve_slot(thread_id=ta, staff_id=staff_a)
    ha, sa = await rt.start_run(
        thread_id=ta, staff_id=staff_a, user_message_id=f"u-{ta}", coro_factory=_runner
    )
    await rt.reserve_slot(thread_id=tb, staff_id=staff_b)
    hb, sb = await rt.start_run(
        thread_id=tb, staff_id=staff_b, user_message_id=f"u-{tb}", coro_factory=_runner
    )

    assert await rt.is_running(ta, staff_id=staff_a) is True
    assert await rt.is_running(ta, staff_id=staff_b) is False
    assert await rt.is_running(ta) is True
    assert await rt.running_thread_ids(staff_id=staff_a) == {ta}
    assert await rt.running_thread_ids(staff_id=staff_b) == {tb}
    assert {ta, tb}.issubset(await rt.running_thread_ids())

    gate.set()
    await asyncio.wait_for(
        asyncio.gather(ha.completed_event.wait(), hb.completed_event.wait()), 5.0
    )
    await sa.close()
    await sb.close()
    assert await rt.running_thread_ids(staff_id=staff_a) == set()


async def test_sse_concurrency_limit_enforced_and_released(
    runtime_ctx: tuple[
        ThreadRunRuntime, _ManualClock, async_sessionmaker[AsyncSession] | None, str
    ],
) -> None:
    rt, _clock, _sf, _backend = runtime_ctx
    assert rt.max_active_sse_per_worker == 2

    rt.acquire_sse_slot()
    rt.acquire_sse_slot()
    assert rt.active_sse_count == 2
    with pytest.raises(TooManyRequestsError):
        rt.acquire_sse_slot()

    rt.release_sse_slot()
    assert rt.active_sse_count == 1
    rt.acquire_sse_slot()
    assert rt.active_sse_count == 2
    rt.release_sse_slot()
    rt.release_sse_slot()
    assert rt.active_sse_count == 0
    # 幂等安全不变成负数
    rt.release_sse_slot()
    assert rt.active_sse_count == 0
