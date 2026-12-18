"""Shared SQLAlchemy DeclarativeBase and column dialects for Wings PostgreSQL tables."""

from __future__ import annotations

from sqlalchemy import JSON
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase


class WingsOrmBase(DeclarativeBase):
    """Unified DeclarativeBase for all Wings tables in PostgreSQL `public` schema."""


JSONB_VARIANT = JSON().with_variant(JSONB(), "postgresql")
