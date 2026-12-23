"""受限 CPU 子进程池隔离执行器（ADR-0016）。"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from typing import ParamSpec, TypeVar

P = ParamSpec("P")
T = TypeVar("T")

DEFAULT_CPU_POOL_MAX_WORKERS = 2


class CpuSubprocessPool:
    """惰性启动的受限 `ProcessPoolExecutor` 包装器，隔离 CPU 密集任务免阻塞事件循环。"""

    def __init__(self, *, max_workers: int = DEFAULT_CPU_POOL_MAX_WORKERS) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be >= 1")
        self._max_workers = max_workers
        self._executor: ProcessPoolExecutor | None = None

    @property
    def max_workers(self) -> int:
        """返回子进程池最大并发进程数上限。"""
        return self._max_workers

    def _ensure_executor(self) -> ProcessPoolExecutor:
        if self._executor is None:
            self._executor = ProcessPoolExecutor(max_workers=self._max_workers)
        return self._executor

    async def run(self, fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
        """在独立 OS 子进程中执行可序列化的顶层函数并返回结果。"""
        executor = self._ensure_executor()
        loop = asyncio.get_running_loop()
        bound: Callable[[], T] = functools.partial(fn, *args, **kwargs)
        return await loop.run_in_executor(executor, bound)

    def shutdown(self, *, wait: bool = True, cancel_futures: bool = False) -> None:
        """同步关闭底层子进程池并释放 OS 进程资源。"""
        executor = self._executor
        self._executor = None
        if executor is not None:
            executor.shutdown(wait=wait, cancel_futures=cancel_futures)

    async def aclose(self, *, wait: bool = True, cancel_futures: bool = False) -> None:
        """在线程池中异步执行子进程池关闭，避免阻塞当前事件循环。"""
        executor = self._executor
        self._executor = None
        if executor is None:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            None,
            functools.partial(executor.shutdown, wait=wait, cancel_futures=cancel_futures),
        )
