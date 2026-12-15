"""Shared pytest fixtures, including Windows SelectorEventLoop policy for psycopg3 async."""

from __future__ import annotations

import asyncio
import os
import sys

# Prevent local .env ARK_MODEL_OVERRIDE from altering deterministic tier-routing/cost tests.
os.environ.setdefault("ARK_MODEL_OVERRIDE", " ")

if sys.platform == "win32":
    # psycopg3 async requires SelectorEventLoop on Windows (Python 3.12)
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())  # pyright: ignore[reportDeprecated]
