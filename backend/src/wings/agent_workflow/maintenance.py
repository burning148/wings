"""Checkpoint TTL maintenance for PostgreSQL `langgraph` schema (ADR-0003 / ADR-0005).

Deletes ONLY expired terminal checkpoint rows (`checkpoints`, `checkpoint_blobs`,
`checkpoint_writes`) inside the isolated `langgraph` schema.
NEVER deletes checkpoints belonging to active `pending_approval` or `processing` entities,
and NEVER writes or deletes any row in `public` domain or audit tables.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

import psycopg
from psycopg import sql
from pydantic import BaseModel, ConfigDict, Field

from wings.agent_workflow.checkpointer import _to_libpq_dsn  # pyright: ignore[reportPrivateUsage]

_TICKET_THREAD_RE = re.compile(r"^ticket:(?P<entity_id>[^:]+):turn:(?P<turn_no>\d+)$")
_COMPLIANCE_REVIEW_THREAD_RE = re.compile(
    r"^compliance_review:(?P<entity_id>[^:]+)(?::turn:(?P<turn_no>\d+))?$"
)


def _empty_str_list() -> list[str]:
    return []


class PruneCheckpointsReport(BaseModel):
    """Structured summary of a `langgraph` checkpoint TTL pruning run."""

    model_config = ConfigDict(extra="forbid")

    schema_name: str
    older_than_days: int = Field(ge=0)
    cutoff_utc: datetime
    dry_run: bool
    inspected_threads: int = Field(ge=0)
    pruned_threads: list[str] = Field(default_factory=_empty_str_list)
    preserved_active_threads: list[str] = Field(default_factory=_empty_str_list)
    preserved_recent_threads: list[str] = Field(default_factory=_empty_str_list)
    deleted_checkpoints: int = Field(ge=0)
    deleted_blobs: int = Field(ge=0)
    deleted_writes: int = Field(ge=0)


def _table_exists(conn: psycopg.Connection[Any], schema: str, table: str) -> bool:
    row = conn.execute(
        """
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = %s AND table_name = %s
        LIMIT 1
        """,
        (schema, table),
    ).fetchone()
    return row is not None


def _load_active_protected_keys(
    conn: psycopg.Connection[Any],
) -> tuple[set[str], set[tuple[str, int]], set[tuple[str, str, int]], set[str]]:
    """Read-only inspection of `public` domain tables to identify active/pending threads."""
    active_ticket_threads: set[str] = set()
    active_ticket_turns: set[tuple[str, int]] = set()
    pending_approvals: set[tuple[str, str, int]] = set()
    active_cr_ids: set[str] = set()

    if _table_exists(conn, "public", "tickets"):
        for tid, turn_no, thread_id in conn.execute(
            """
            SELECT id, turn_no, thread_id
            FROM public.tickets
            WHERE status IN ('pending_approval', 'processing')
            """
        ).fetchall():
            if thread_id:
                active_ticket_threads.add(str(thread_id))
            active_ticket_turns.add((str(tid), int(turn_no)))

    if _table_exists(conn, "public", "approval_requests"):
        for entity_type, entity_id, turn_no in conn.execute(
            """
            SELECT entity_type, entity_id, turn_no
            FROM public.approval_requests
            WHERE status = 'pending'
            """
        ).fetchall():
            et = str(entity_type)
            eid = str(entity_id)
            tno = int(turn_no)
            pending_approvals.add((et, eid, tno))
            if et == "ComplianceReview":
                active_cr_ids.add(eid)

    if _table_exists(conn, "public", "compliance_reviews"):
        for (cr_id,) in conn.execute(
            """
            SELECT id
            FROM public.compliance_reviews
            WHERE status IN ('pending_approval', 'processing')
            """
        ).fetchall():
            active_cr_ids.add(str(cr_id))

    return active_ticket_threads, active_ticket_turns, pending_approvals, active_cr_ids


def _is_thread_protected(
    thread_id: str,
    *,
    active_ticket_threads: set[str],
    active_ticket_turns: set[tuple[str, int]],
    pending_approvals: set[tuple[str, str, int]],
    active_cr_ids: set[str],
) -> bool:
    m_ticket = _TICKET_THREAD_RE.match(thread_id)
    if m_ticket is not None:
        entity_id = m_ticket.group("entity_id")
        turn_no = int(m_ticket.group("turn_no"))
        return (
            thread_id in active_ticket_threads
            or (entity_id, turn_no) in active_ticket_turns
            or ("Ticket", entity_id, turn_no) in pending_approvals
        )

    m_cr = _COMPLIANCE_REVIEW_THREAD_RE.match(thread_id)
    if m_cr is not None:
        entity_id = m_cr.group("entity_id")
        turn_raw = m_cr.group("turn_no")
        turn_no = int(turn_raw) if turn_raw is not None else 1
        return (
            entity_id in active_cr_ids
            or ("ComplianceReview", entity_id, turn_no) in pending_approvals
        )

    # Unrecognized thread naming pattern: preserve conservatively
    return True


def _normalize_ts(ts: datetime | None) -> datetime | None:
    if ts is None:
        return None
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def prune_expired_checkpoints(
    database_url: str,
    *,
    older_than_days: int = 7,
    schema: str = "langgraph",
    dry_run: bool = False,
    now_utc: datetime | None = None,
) -> PruneCheckpointsReport:
    """Prune expired terminal threads in `langgraph` schema without touching `public` tables."""
    if older_than_days < 0:
        raise ValueError("older_than_days must be >= 0")

    effective_now = (now_utc or datetime.now(tz=UTC)).astimezone(UTC)
    cutoff_utc = effective_now - timedelta(days=older_than_days)
    dsn = _to_libpq_dsn(database_url)

    with psycopg.connect(dsn) as conn:
        if not _table_exists(conn, schema, "checkpoints"):
            return PruneCheckpointsReport(
                schema_name=schema,
                older_than_days=older_than_days,
                cutoff_utc=cutoff_utc,
                dry_run=dry_run,
                inspected_threads=0,
                deleted_checkpoints=0,
                deleted_blobs=0,
                deleted_writes=0,
            )

        (
            active_ticket_threads,
            active_ticket_turns,
            pending_approvals,
            active_cr_ids,
        ) = _load_active_protected_keys(conn)

        thread_rows = conn.execute(
            sql.SQL(
                """
                SELECT
                    thread_id,
                    MAX(
                        CASE
                            WHEN checkpoint ? 'ts' AND checkpoint->>'ts' IS NOT NULL
                            THEN (checkpoint->>'ts')::timestamptz
                            ELSE NULL
                        END
                    ) AS latest_ts
                FROM {}.checkpoints
                GROUP BY thread_id
                ORDER BY thread_id
                """
            ).format(sql.Identifier(schema))
        ).fetchall()

        eligible_threads: list[str] = []
        preserved_active: list[str] = []
        preserved_recent: list[str] = []

        for raw_thread_id, raw_latest_ts in thread_rows:
            tid = str(raw_thread_id)
            if _is_thread_protected(
                tid,
                active_ticket_threads=active_ticket_threads,
                active_ticket_turns=active_ticket_turns,
                pending_approvals=pending_approvals,
                active_cr_ids=active_cr_ids,
            ):
                preserved_active.append(tid)
                continue

            latest_ts = _normalize_ts(raw_latest_ts)
            if latest_ts is None or latest_ts >= cutoff_utc:
                preserved_recent.append(tid)
                continue

            eligible_threads.append(tid)

        deleted_checkpoints = 0
        deleted_blobs = 0
        deleted_writes = 0

        if eligible_threads:
            has_writes = _table_exists(conn, schema, "checkpoint_writes")
            has_blobs = _table_exists(conn, schema, "checkpoint_blobs")

            if dry_run:
                if has_writes:
                    r_w = conn.execute(
                        sql.SQL(
                            "SELECT COUNT(*) FROM {}.checkpoint_writes WHERE thread_id = ANY(%s)"
                        ).format(sql.Identifier(schema)),
                        (eligible_threads,),
                    ).fetchone()
                    deleted_writes = int(r_w[0]) if r_w is not None else 0
                if has_blobs:
                    r_b = conn.execute(
                        sql.SQL(
                            "SELECT COUNT(*) FROM {}.checkpoint_blobs WHERE thread_id = ANY(%s)"
                        ).format(sql.Identifier(schema)),
                        (eligible_threads,),
                    ).fetchone()
                    deleted_blobs = int(r_b[0]) if r_b is not None else 0
                r_c = conn.execute(
                    sql.SQL("SELECT COUNT(*) FROM {}.checkpoints WHERE thread_id = ANY(%s)").format(
                        sql.Identifier(schema)
                    ),
                    (eligible_threads,),
                ).fetchone()
                deleted_checkpoints = int(r_c[0]) if r_c is not None else 0
            else:
                if has_writes:
                    cur_w = conn.execute(
                        sql.SQL(
                            "DELETE FROM {}.checkpoint_writes WHERE thread_id = ANY(%s)"
                        ).format(sql.Identifier(schema)),
                        (eligible_threads,),
                    )
                    deleted_writes = max(int(cur_w.rowcount), 0)
                if has_blobs:
                    cur_b = conn.execute(
                        sql.SQL("DELETE FROM {}.checkpoint_blobs WHERE thread_id = ANY(%s)").format(
                            sql.Identifier(schema)
                        ),
                        (eligible_threads,),
                    )
                    deleted_blobs = max(int(cur_b.rowcount), 0)
                cur_c = conn.execute(
                    sql.SQL("DELETE FROM {}.checkpoints WHERE thread_id = ANY(%s)").format(
                        sql.Identifier(schema)
                    ),
                    (eligible_threads,),
                )
                deleted_checkpoints = max(int(cur_c.rowcount), 0)
                conn.commit()

        return PruneCheckpointsReport(
            schema_name=schema,
            older_than_days=older_than_days,
            cutoff_utc=cutoff_utc,
            dry_run=dry_run,
            inspected_threads=len(thread_rows),
            pruned_threads=eligible_threads,
            preserved_active_threads=preserved_active,
            preserved_recent_threads=preserved_recent,
            deleted_checkpoints=deleted_checkpoints,
            deleted_blobs=deleted_blobs,
            deleted_writes=deleted_writes,
        )
