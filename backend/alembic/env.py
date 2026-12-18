"""Alembic migration environment managing public schema while ignoring langgraph schema."""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

import wings.domain_ledger.models
import wings.platform.hitl.models
import wings.platform.workspace.models  # noqa: F401
from wings.api.bootstrap import alembic_include_name, to_sqlalchemy_psycopg_url
from wings.compliance_knowledge.models import ComplianceKnowledgeBase
from wings.delivery_and_audit.models import DeliveryAuditBase
from wings.platform.db import WingsOrmBase

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = [
    WingsOrmBase.metadata,
    ComplianceKnowledgeBase.metadata,
    DeliveryAuditBase.metadata,
]


def _resolve_database_url() -> str:
    configured = config.get_main_option("sqlalchemy.url")
    if configured:
        return to_sqlalchemy_psycopg_url(configured)
    env_url = os.environ.get(
        "DATABASE_URL",
        "postgresql+psycopg://wings:wings_dev_password_change_me@127.0.0.1:5432/wings_demo",
    )
    return to_sqlalchemy_psycopg_url(env_url)


def run_migrations_offline() -> None:
    """Run migrations in offline mode without an active DB connection."""
    url = _resolve_database_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        include_name=alembic_include_name,
        version_table_schema="public",
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in online mode against PostgreSQL."""
    section = config.get_section(config.config_ini_section) or {}
    section["sqlalchemy.url"] = _resolve_database_url()

    connectable = engine_from_config(
        section,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            include_name=alembic_include_name,
            version_table_schema="public",
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
