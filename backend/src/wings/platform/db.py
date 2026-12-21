"""Wings PostgreSQL 数据表共享的 SQLAlchemy DeclarativeBase 与列方言定义。"""

from __future__ import annotations

from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


class WingsOrmBase(DeclarativeBase):
    """PostgreSQL `public` Schema 下所有 Wings 数据表的统一 DeclarativeBase。"""


JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")
