"""共享 pytest fixture，包含适用于 psycopg3 异步模式的 Windows SelectorEventLoop 策略。"""

from __future__ import annotations

import asyncio
import os
import sys

# 防止本地 .env 中的 ARK_MODEL_OVERRIDE 干扰确定性分级路由与成本测试。
os.environ.setdefault("ARK_MODEL_OVERRIDE", " ")

if sys.platform == "win32":
    # psycopg3 异步模式在 Windows（Python 3.12）上依赖 SelectorEventLoop
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]
