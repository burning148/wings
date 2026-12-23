"""Spec 1A-T6（#63）真实 APP_WORKERS=2 多进程启动冒烟与跨进程闭环测试。

通过独立随机空闲端口启动真实双 Worker 子进程（Windows/Linux 通用），验证：
1. `wings.api.bootstrap`（`APP_WORKERS=2`、`USE_FAKE_PROVIDER=true`）成功完成咨询锁迁移、
   双 Worker 派生、`/healthz` 与 `/readyz` 返回 `200`；
2. 双 Worker 并发发起对话 SSE 流、标准 `id: {run_id}:{seq}` 输出、
   `Last-Event-ID` 增量续传（零重复帧）与 `POST /run/stop` 闭环；
3. 子进程在 `finally` 中可靠终止并等待退出，不留残留进程。
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest

from wings.api.bootstrap import to_sync_psycopg_dsn

DEFAULT_T6_DB_URL = (
    "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_spec1a_t6"
)
BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent
CONFIG_DIR = REPO_ROOT / "config"


def _resolve_db_url() -> str:
    return (
        os.environ.get("WINGS_EVAL_DATABASE_URL")
        or os.environ.get("EVAL_DATABASE_URL")
        or os.environ.get("DATABASE_URL")
        or DEFAULT_T6_DB_URL
    )


def _require_postgres(db_url: str) -> None:
    try:
        with psycopg.connect(to_sync_psycopg_dsn(db_url), connect_timeout=2) as conn:
            conn.execute("SELECT 1")
    except Exception as exc:
        pytest.skip(f"PostgreSQL not reachable: {exc}")


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _terminate_process_tree(proc: subprocess.Popen[str], *, timeout: float = 10.0) -> None:
    """可靠终止主进程及其派生的全部 Worker 子进程，防止僵尸进程残留。"""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        # Windows 下 uvicorn workers=2 会派生子进程，直接 terminate() 可能仅杀掉父进程
        subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5.0)
    else:
        proc.terminate()
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5.0)


def _parse_sse_frames(raw_text: str) -> list[tuple[str | None, dict[str, Any]]]:
    """解析 SSE 文本流中的 `(event_id, json_payload)` 帧列表（忽略心跳注释）。"""
    frames: list[tuple[str | None, dict[str, Any]]] = []
    current_id: str | None = None
    data_lines: list[str] = []

    def _flush() -> None:
        nonlocal current_id, data_lines
        if data_lines:
            joined = "\n".join(data_lines)
            payload = json.loads(joined)
            frames.append((current_id, payload))
        current_id = None
        data_lines = []

    for line in raw_text.splitlines():
        if line == "":
            _flush()
            continue
        if line.startswith(":"):
            continue
        if line.startswith("id:"):
            current_id = line.split(":", 1)[1].strip()
        elif line.startswith("data:"):
            data_lines.append(line.split(":", 1)[1].strip())
    _flush()
    return frames


def _seq_from_event_id(event_id: str | None) -> int:
    assert event_id is not None and ":" in event_id, f"Missing SSE event id: {event_id!r}"
    return int(event_id.rsplit(":", 1)[1])


async def _wait_for_ready(
    base_url: str,
    proc: subprocess.Popen[Any],
    *,
    log_path: Path | None = None,
    timeout: float = 35.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_error = ""
    async with httpx.AsyncClient(base_url=base_url, timeout=5.0, trust_env=False) as client:
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                log_tail = (
                    log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
                    if log_path is not None and log_path.is_file()
                    else ""
                )
                raise AssertionError(
                    f"Server process exited prematurely with code {proc.returncode}.\n"
                    f"LOG:\n{log_tail}"
                )
            try:
                hz = await client.get("/healthz")
                rz = await client.get("/readyz")
                if hz.status_code == 200 and rz.status_code == 200:
                    return rz.json()
                last_error = f"healthz={hz.status_code} readyz={rz.status_code} body={rz.text}"
            except Exception as exc:
                last_error = repr(exc)
            await asyncio.sleep(0.3)
    log_tail = (
        log_path.read_text(encoding="utf-8", errors="replace")[-3000:]
        if log_path is not None and log_path.is_file()
        else ""
    )
    raise AssertionError(
        f"Server did not become ready within {timeout}s. Last error: {last_error}\nLOG:\n{log_tail}"
    )


async def _login_cookie(client: httpx.AsyncClient) -> str:
    resp = await client.post(
        "/api/v1/auth/login",
        json={"account": "lin.xiao@wings-hr.cn", "password": "wings-staff-123"},
    )
    assert resp.status_code == 200, f"Login failed: {resp.status_code} {resp.text}"
    cookie = resp.headers.get("set-cookie", "")
    assert cookie, "Missing session cookie"
    return cookie.split(";", 1)[0]


def _count_worker_processes(parent_pid: int) -> int:
    """沿进程树 BFS 统计由 uvicorn 派生的真实 Worker 子进程数量。"""
    if sys.platform == "win32":
        ps_cmd = (
            "$all = Get-CimInstance Win32_Process "
            "| Select-Object ProcessId,ParentProcessId,CommandLine; "
            f"$queue = @({parent_pid}); $workers = 0; "
            "while ($queue.Count -gt 0) { "
            "  $cur = $queue[0]; "
            "  $queue = if ($queue.Count -gt 1) { $queue[1..($queue.Count-1)] } else { @() }; "
            "  foreach ($k in ($all | Where-Object { $_.ParentProcessId -eq $cur })) { "
            "    if ($k.CommandLine -match 'multiprocessing-fork') { $workers++ }; "
            "    $queue += $k.ProcessId "
            "  } "
            "}; Write-Output $workers"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_cmd],
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            return int(res.stdout.strip())
        except ValueError:
            return 0
    res = subprocess.run(
        ["pgrep", "-P", str(parent_pid)],
        capture_output=True,
        text=True,
        check=False,
    )
    return len([line for line in res.stdout.splitlines() if line.strip()])


def _make_base_env(db_url: str, port: int) -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = f"{BACKEND_DIR / 'src'};{REPO_ROOT}"
    env["DATABASE_URL"] = db_url
    env["APP_ENV"] = "local"
    env["APP_ROLE"] = "all"
    env["APP_HOST"] = "127.0.0.1"
    env["APP_PORT"] = str(port)
    env["APP_WORKERS"] = "2"
    env["USE_FAKE_PROVIDER"] = "true"
    env["ALLOW_SINGLE_PROVIDER_DEGRADED"] = "true"
    env["FRONTEND_DIST_DIR"] = ""
    env["CONFIG_DIR"] = str(CONFIG_DIR)
    env["RUN_DELTA_FLUSH_INTERVAL_MS"] = "30"
    env["RUN_DELTA_FLUSH_MIN_CHARS"] = "4"
    env["LISTEN_POLL_INTERVAL_SECONDS"] = "0.2"
    return env


def _clean_workspace_tables(db_url: str) -> None:
    with psycopg.connect(to_sync_psycopg_dsn(db_url), autocommit=True) as conn:
        for tbl in (
            "run_stream_events",
            "active_thread_runs",
            "platform_background_jobs",
            "work_thread_messages",
            "staff_thread_states",
            "work_threads",
        ):
            conn.execute(f"DELETE FROM public.{tbl}")


@pytest.mark.asyncio
async def test_app_workers_2_bootstrap_smoke_health_resume_and_stop(tmp_path: Path) -> None:
    """真实启动 `wings.api.bootstrap`（APP_WORKERS=2），验证探针、并发 SSE、续传与停止。"""
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    _clean_workspace_tables(db_url)

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = _make_base_env(db_url, port)
    log_path = tmp_path / "bootstrap_workers2.log"

    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [sys.executable, "-m", "wings.api.bootstrap"],
            cwd=BACKEND_DIR,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            ready_body = await _wait_for_ready(base_url, proc, log_path=log_path, timeout=40.0)
            assert ready_body["status"] == "ready"
            assert ready_body["checks"]["database"]["ok"] is True
            if "event_bus" in ready_body["checks"]:
                assert ready_body["checks"]["event_bus"]["ok"] is True
            worker_count = _count_worker_processes(proc.pid)
            assert worker_count >= 2, (
                f"Expected >=2 spawned worker processes under pid={proc.pid}, got {worker_count}"
            )

            async with httpx.AsyncClient(
                base_url=base_url, timeout=30.0, trust_env=False
            ) as client:
                cookie = await _login_cookie(client)
                headers = {"Cookie": cookie}

                # 并发发起 2 条 SSE 对话流，验证双 Worker 均可处理并输出标准 id: {run_id}:{seq}
                async def _run_lazy_stream(
                    idx: int,
                ) -> tuple[str, list[tuple[str | None, dict[str, Any]]]]:
                    resp = await client.post(
                        "/api/v1/workspace/threads/messages/stream",
                        headers=headers,
                        json={
                            "content": (
                                f"双Worker并发冒烟验证 #{idx}：请简要说明当前在册工单核查流程。"
                            )
                        },
                    )
                    assert resp.status_code == 200, (
                        f"Stream #{idx} failed: {resp.status_code} {resp.text}"
                    )
                    frames = _parse_sse_frames(resp.text)
                    assert frames, f"Stream #{idx} returned no SSE frames"
                    thread_created = next(
                        (p for _, p in frames if p.get("type") == "thread_created"),
                        None,
                    )
                    assert thread_created is not None, f"Missing thread_created in frames: {frames}"
                    thread_id = str(thread_created["thread_id"])
                    return thread_id, frames

                (thread_id_1, frames_1), (thread_id_2, frames_2) = await asyncio.gather(
                    _run_lazy_stream(1),
                    _run_lazy_stream(2),
                )
                assert thread_id_1 != thread_id_2
                assert any(p.get("type") == "done" for _, p in frames_1)
                assert any(p.get("type") == "done" for _, p in frames_2)

                # 校验所有持久化帧都携带标准 `{run_id}:{seq}` id 且严格单调递增
                seqs_1 = [_seq_from_event_id(eid) for eid, _ in frames_1]
                assert seqs_1 == sorted(seqs_1) and len(seqs_1) == len(set(seqs_1))
                assert len(seqs_1) >= 2

                # 使用首帧 event_id 作为 Last-Event-ID 发起增量续传，验证零重复帧且直达终态 done
                first_event_id = frames_1[0][0]
                first_seq = _seq_from_event_id(first_event_id)
                assert first_event_id is not None

                resume_resp = await client.get(
                    f"/api/v1/workspace/threads/{thread_id_1}/run/stream",
                    headers={**headers, "Last-Event-ID": first_event_id},
                )
                assert resume_resp.status_code == 200, (
                    f"Resume failed: {resume_resp.status_code} {resume_resp.text}"
                )
                resumed_frames = _parse_sse_frames(resume_resp.text)
                assert resumed_frames, "Expected incremental frames after Last-Event-ID"
                resumed_seqs = [_seq_from_event_id(eid) for eid, _ in resumed_frames]
                assert all(seq > first_seq for seq in resumed_seqs), (
                    f"Duplicate or out-of-order frame detected: "
                    f"cursor={first_seq}, resumed={resumed_seqs}"
                )
                assert resumed_seqs == seqs_1[1:]
                assert resumed_frames[-1][1].get("type") == "done"

                # 验证 POST /run/stop 幂等闭环（对刚完成运行返回 200 WorkThreadDetail）
                stop_resp = await client.post(
                    f"/api/v1/workspace/threads/{thread_id_2}/run/stop",
                    headers=headers,
                )
                assert stop_resp.status_code == 200, (
                    f"Stop failed: {stop_resp.status_code} {stop_resp.text}"
                )
                detail = stop_resp.json()
                assert detail["id"] == thread_id_2
                assert detail["is_running"] is False

                # 验证数据库存在来自真实双进程的运行记录与事件
                with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
                    run_rows = conn.execute(
                        "SELECT worker_id, status FROM public.active_thread_runs "
                        "WHERE thread_id = ANY(%s)",
                        ([thread_id_1, thread_id_2],),
                    ).fetchall()
                    assert len(run_rows) == 2
                    assert all(status == "completed" for _, status in run_rows)
        finally:
            _terminate_process_tree(proc)
            assert proc.poll() is not None, "Server process did not exit cleanly"


_SLOW_FACTORY_SOURCE = """
from __future__ import annotations

import asyncio
import inspect
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

from wings.api.app import create_app
from wings.api.config import AppSettings
from wings.model_gateway import ProviderName
from wings.model_gateway.adapters import FakeLLMProviderAdapter
from wings.model_gateway.demo_fake import build_deterministic_demo_fake_handler
from wings.model_gateway.types import ProviderInvocation, ProviderResponse, TokenUsage


class _SlowStreamingAdapter(FakeLLMProviderAdapter):
    async def invoke(self, invocation: ProviderInvocation) -> ProviderResponse:
        entity_type = str(invocation.metadata.get("entity_type") or "")
        if entity_type not in ("Copilot", "ThreadCommand"):
            return await super().invoke(invocation)

        outcome = self._handler(invocation) if self._handler is not None else None
        if outcome is None or getattr(outcome, "tool_calls", None):
            return await super().invoke(invocation)

        for idx in range(1, 41):
            if invocation.on_text_delta is not None:
                chunk = f"跨进程分片-{idx:02d}-持续输出内容用于验证续传与显式停止。"
                maybe = invocation.on_text_delta(chunk)
                if inspect.isawaitable(maybe):
                    await maybe
            await asyncio.sleep(0.25)

        return ProviderResponse(
            provider=self.provider_name,
            model_id=invocation.model_id,
            content=outcome.content,
            usage=TokenUsage(input_tokens=20, output_tokens=60),
        )


def create_slow_app():
    settings = AppSettings()
    adapter = _SlowStreamingAdapter(
        provider_name=ProviderName.DOUBAO_ARK,
        handler=build_deterministic_demo_fake_handler(),
    )
    return create_app(
        settings=settings,
        validate_gateway_on_startup=False,
        llm_adapters={
            ProviderName.DOUBAO_ARK: adapter,
            ProviderName.GOOGLE_GEMINI: adapter,
        },
    )
"""


@pytest.mark.asyncio
async def test_app_workers_2_live_run_resume_and_cross_worker_stop(tmp_path: Path) -> None:
    """在真实双 Worker 子进程下，验证活跃运行断开重连 Last-Event-ID 续传与 POST /run/stop 取消。"""
    db_url = _resolve_db_url()
    _require_postgres(db_url)
    _clean_workspace_tables(db_url)

    factory_file = tmp_path / "slow_smoke_factory.py"
    factory_file.write_text(_SLOW_FACTORY_SOURCE, encoding="utf-8")
    runner_file = tmp_path / "run_slow_server.py"
    log_path = tmp_path / "slow_workers2.log"
    port = _find_free_port()
    runner_file.write_text(
        (
            "import asyncio, sys, uvicorn\n"
            "if sys.platform == 'win32':\n"
            "    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())\n"
            f"sys.path.insert(0, {str(tmp_path)!r})\n"
            "def main() -> None:\n"
            f"    uvicorn.run('slow_smoke_factory:create_slow_app', factory=True, "
            f"host='127.0.0.1', port={port}, workers=2, "
            f"loop='none' if sys.platform == 'win32' else 'auto')\n"
            "if __name__ == '__main__':\n"
            "    main()\n"
        ),
        encoding="utf-8",
    )

    base_url = f"http://127.0.0.1:{port}"
    env = _make_base_env(db_url, port)
    env["PYTHONPATH"] = f"{tmp_path};{env['PYTHONPATH']}"

    with log_path.open("w", encoding="utf-8") as log_file:
        proc = subprocess.Popen(
            [sys.executable, str(runner_file)],
            cwd=BACKEND_DIR,
            env=env,
            stdout=log_file,
            stderr=subprocess.STDOUT,
            text=True,
        )
        try:
            ready_body = await _wait_for_ready(base_url, proc, log_path=log_path, timeout=40.0)
            assert ready_body["status"] == "ready"
            assert _count_worker_processes(proc.pid) >= 2

            async with httpx.AsyncClient(
                base_url=base_url, timeout=20.0, trust_env=False
            ) as client:
                cookie = await _login_cookie(client)
                headers = {"Cookie": cookie}

                # 1. 打开流式运行，读取 thread_created 与首个 delta 帧后主动断开模拟切页/掉线
                thread_id: str | None = None
                seen_seqs: list[int] = []
                last_event_id: str | None = None
                async with client.stream(
                    "POST",
                    "/api/v1/workspace/threads/messages/stream",
                    headers=headers,
                    json={"content": "请持续分片输出以验证双Worker运行中断点续传与停止闭环。"},
                ) as stream_resp:
                    assert stream_resp.status_code == 200
                    cur_id: str | None = None
                    cur_data: list[str] = []
                    async for line in stream_resp.aiter_lines():
                        if line.startswith(":"):
                            continue
                        if line.startswith("id:"):
                            cur_id = line.split(":", 1)[1].strip()
                        elif line.startswith("data:"):
                            cur_data.append(line.split(":", 1)[1].strip())
                        elif line == "" and cur_data:
                            payload = json.loads("\n".join(cur_data))
                            cur_data = []
                            if cur_id is not None:
                                seen_seqs.append(_seq_from_event_id(cur_id))
                                last_event_id = cur_id
                            if payload.get("type") == "error":
                                raise AssertionError(f"Unexpected error frame: {payload}")
                            if payload.get("type") == "thread_created":
                                thread_id = str(payload["thread_id"])
                                if last_event_id is not None:
                                    break
                            cur_id = None

                assert thread_id is not None
                assert last_event_id is not None
                cursor_seq = _seq_from_event_id(last_event_id)

                # 2. 携带 Last-Event-ID 重连续传并同步触发 POST /run/stop 取消活跃运行
                async def _consume_resume() -> list[tuple[str | None, dict[str, Any]]]:
                    frames: list[tuple[str | None, dict[str, Any]]] = []
                    async with client.stream(
                        "GET",
                        f"/api/v1/workspace/threads/{thread_id}/run/stream",
                        headers={**headers, "Last-Event-ID": last_event_id},
                    ) as resume_resp:
                        assert resume_resp.status_code == 200
                        cur_id_r: str | None = None
                        cur_data_r: list[str] = []
                        async for line in resume_resp.aiter_lines():
                            if line.startswith(":"):
                                continue
                            if line.startswith("id:"):
                                cur_id_r = line.split(":", 1)[1].strip()
                            elif line.startswith("data:"):
                                cur_data_r.append(line.split(":", 1)[1].strip())
                            elif line == "" and cur_data_r:
                                payload = json.loads("\n".join(cur_data_r))
                                frames.append((cur_id_r, payload))
                                cur_id_r = None
                                cur_data_r = []
                                if payload.get("type") in ("done", "error"):
                                    break
                    return frames

                resume_task = asyncio.create_task(_consume_resume())
                await asyncio.sleep(0.5)
                stop_resp = await client.post(
                    f"/api/v1/workspace/threads/{thread_id}/run/stop",
                    headers=headers,
                )
                assert stop_resp.status_code == 200, (
                    f"Stop failed: {stop_resp.status_code} {stop_resp.text}"
                )
                detail = stop_resp.json()
                assert detail["id"] == thread_id

                resumed_frames = await asyncio.wait_for(resume_task, timeout=15.0)
                with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
                    debug_run = conn.execute(
                        "SELECT run_id, worker_id, status, cancel_requested "
                        "FROM public.active_thread_runs WHERE thread_id = %s",
                        (thread_id,),
                    ).fetchall()
                    debug_events = conn.execute(
                        "SELECT seq, event_type FROM public.run_stream_events "
                        "WHERE thread_id = %s ORDER BY seq",
                        (thread_id,),
                    ).fetchall()
                assert resumed_frames, (
                    f"Expected resumed frames after cursor={last_event_id} (seen={seen_seqs}). "
                    f"DB run={debug_run}, events={debug_events}"
                )
                resumed_seqs = [_seq_from_event_id(eid) for eid, _ in resumed_frames]
                assert all(seq > cursor_seq for seq in resumed_seqs), (
                    f"Duplicate frames after cursor {cursor_seq}: {resumed_seqs}"
                )
                assert resumed_seqs == sorted(resumed_seqs) and len(resumed_seqs) == len(
                    set(resumed_seqs)
                )
                assert resumed_frames[-1][1].get("type") == "done"

                # 3. 确认数据库租约记录已落盘为 stopped
                with psycopg.connect(to_sync_psycopg_dsn(db_url)) as conn:
                    row = conn.execute(
                        "SELECT status, cancel_requested, worker_id FROM public.active_thread_runs "
                        "WHERE thread_id = %s",
                        (thread_id,),
                    ).fetchone()
                    assert row is not None
                    assert row[0] == "stopped", (
                        f"Expected stopped, got row={row}, "
                        f"stop_detail_running={detail.get('is_running')}, "
                        f"last_frame={resumed_frames[-1]}"
                    )
                    assert bool(row[1]) is True
        finally:
            _terminate_process_tree(proc)
            assert proc.poll() is not None, "Slow server process did not exit cleanly"
