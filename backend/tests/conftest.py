"""Shared pytest fixtures, including Windows SelectorEventLoop policy for psycopg3 async."""

from __future__ import annotations

import asyncio
import sys

if sys.platform == "win32":
    # psycopg3 async requires SelectorEventLoop on Windows (Python 3.12)
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]
