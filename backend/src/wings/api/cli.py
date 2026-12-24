"""Wings 运维与维护命令行工具（`wings maintenance prune-checkpoints ...`）。"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from wings.api.config import AppSettings
from wings.platform.agent_runtime import (
    ALL_TTL_TARGETS,
    prune_expired_checkpoints,
    run_ttl_cleanup,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="wings",
        description="Wings Phase 1 platform operational & maintenance CLI.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    maint_parser = subparsers.add_parser(
        "maintenance",
        help="Database & runtime maintenance commands.",
    )
    maint_sub = maint_parser.add_subparsers(dest="maintenance_command", required=True)

    prune_parser = maint_sub.add_parser(
        "prune-checkpoints",
        help=(
            "Delete expired terminal checkpoints ONLY in PostgreSQL `langgraph` schema "
            "(never touches active `pending_approval` threads or `public` domain/audit tables)."
        ),
    )
    prune_parser.add_argument(
        "--older-than-days",
        type=int,
        default=7,
        help="Delete terminal threads whose latest checkpoint is older than N days (default: 7).",
    )
    prune_parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Optional PostgreSQL URL override (defaults to AppSettings.database_url).",
    )
    prune_parser.add_argument(
        "--schema",
        type=str,
        default="langgraph",
        help="LangGraph checkpoint schema name (default: langgraph).",
    )
    prune_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report eligible terminal checkpoints without deleting any rows.",
    )
    prune_parser.add_argument(
        "--json",
        dest="output_json",
        action="store_true",
        help="Emit structured JSON report to stdout.",
    )

    ttl_parser = maint_sub.add_parser(
        "ttl-cleanup",
        help=(
            "Run unified tiered TTL cleanup across run_stream_events (batched), "
            "active_thread_runs, platform_background_jobs, and langgraph checkpoints."
        ),
    )
    ttl_parser.add_argument(
        "--target",
        dest="targets",
        action="append",
        default=None,
        help=(
            "Cleanup target(s): all or any of "
            + ", ".join(ALL_TTL_TARGETS)
            + " (repeatable or comma-separated; default: all)."
        ),
    )
    ttl_parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Optional PostgreSQL URL override (defaults to AppSettings.database_url).",
    )
    ttl_parser.add_argument(
        "--schema",
        type=str,
        default="langgraph",
        help="LangGraph checkpoint schema name (default: langgraph).",
    )
    ttl_parser.add_argument(
        "--run-leases-retention-days",
        type=int,
        default=None,
        help="Retention days for terminal active_thread_runs (default from AppSettings: 7).",
    )
    ttl_parser.add_argument(
        "--run-stream-events-retention-hours",
        type=float,
        default=None,
        help="Retention hours for terminal run_stream_events (default from AppSettings: 24).",
    )
    ttl_parser.add_argument(
        "--completed-jobs-retention-days",
        type=int,
        default=None,
        help="Retention days for completed background jobs (default from AppSettings: 7).",
    )
    ttl_parser.add_argument(
        "--dead-letter-jobs-retention-days",
        type=int,
        default=None,
        help="Retention days for dead_letter background jobs (default from AppSettings: 30).",
    )
    ttl_parser.add_argument(
        "--rate-limit-buckets-retention-hours",
        type=float,
        default=None,
        help="Retention hours for expired rate limit buckets (default from AppSettings: 1.0).",
    )
    ttl_parser.add_argument(
        "--checkpoints-retention-days",
        type=int,
        default=None,
        help="Retention days for terminal langgraph checkpoints (default from AppSettings: 7).",
    )
    ttl_parser.add_argument(
        "--events-delete-batch-size",
        type=int,
        default=None,
        help="Batch size per commit when deleting run_stream_events (default: 5000).",
    )
    ttl_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report eligible rows without deleting any records.",
    )
    ttl_parser.add_argument(
        "--json",
        dest="output_json",
        action="store_true",
        help="Emit structured JSON report to stdout.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """注册为 `wings = 'wings.api.cli:main'` 的 CLI 主入口。"""
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "maintenance" and args.maintenance_command == "prune-checkpoints":
        if args.older_than_days < 0:
            parser.error("--older-than-days must be >= 0")

        database_url = args.database_url or AppSettings().database_url
        report = prune_expired_checkpoints(
            database_url,
            older_than_days=args.older_than_days,
            schema=args.schema,
            dry_run=bool(args.dry_run),
        )

        if args.output_json:
            print(json.dumps(report.model_dump(mode="json"), ensure_ascii=False))
        else:
            mode = "DRY-RUN" if report.dry_run else "PRUNED"
            print(
                f"[{mode}] schema={report.schema_name} cutoff={report.cutoff_utc.isoformat()} "
                f"inspected={report.inspected_threads} pruned_threads={len(report.pruned_threads)} "
                f"preserved_active={len(report.preserved_active_threads)} "
                f"preserved_recent={len(report.preserved_recent_threads)} "
                f"deleted=(checkpoints={report.deleted_checkpoints}, "
                f"blobs={report.deleted_blobs}, writes={report.deleted_writes})"
            )
        return 0

    if args.command == "maintenance" and args.maintenance_command == "ttl-cleanup":
        settings = AppSettings()
        database_url = args.database_url or settings.database_url
        leases_days = (
            args.run_leases_retention_days
            if args.run_leases_retention_days is not None
            else settings.run_leases_retention_days
        )
        events_hours = (
            args.run_stream_events_retention_hours
            if args.run_stream_events_retention_hours is not None
            else settings.run_stream_events_retention_hours
        )
        completed_days = (
            args.completed_jobs_retention_days
            if args.completed_jobs_retention_days is not None
            else settings.completed_jobs_retention_days
        )
        dead_letter_days = (
            args.dead_letter_jobs_retention_days
            if args.dead_letter_jobs_retention_days is not None
            else settings.dead_letter_jobs_retention_days
        )
        rate_limit_hours = (
            args.rate_limit_buckets_retention_hours
            if args.rate_limit_buckets_retention_hours is not None
            else settings.rate_limit_buckets_retention_hours
        )
        checkpoints_days = (
            args.checkpoints_retention_days
            if args.checkpoints_retention_days is not None
            else settings.checkpoints_retention_days
        )
        batch_size = (
            args.events_delete_batch_size
            if args.events_delete_batch_size is not None
            else settings.events_delete_batch_size
        )

        if leases_days < 0:
            parser.error("--run-leases-retention-days must be >= 0")
        if events_hours < 0:
            parser.error("--run-stream-events-retention-hours must be >= 0")
        if completed_days < 0:
            parser.error("--completed-jobs-retention-days must be >= 0")
        if dead_letter_days < 0:
            parser.error("--dead-letter-jobs-retention-days must be >= 0")
        if rate_limit_hours < 0:
            parser.error("--rate-limit-buckets-retention-hours must be >= 0")
        if checkpoints_days < 0:
            parser.error("--checkpoints-retention-days must be >= 0")
        if batch_size < 1:
            parser.error("--events-delete-batch-size must be >= 1")

        try:
            ttl_report = run_ttl_cleanup(
                database_url,
                targets=args.targets,
                run_leases_retention_days=leases_days,
                run_stream_events_retention_hours=events_hours,
                completed_jobs_retention_days=completed_days,
                dead_letter_jobs_retention_days=dead_letter_days,
                rate_limit_buckets_retention_hours=rate_limit_hours,
                checkpoints_retention_days=checkpoints_days,
                events_delete_batch_size=batch_size,
                schema=args.schema,
                dry_run=bool(args.dry_run),
            )
        except ValueError as exc:
            parser.error(str(exc))

        if args.output_json:
            print(json.dumps(ttl_report.model_dump(mode="json"), ensure_ascii=False))
        else:
            mode = "DRY-RUN" if ttl_report.dry_run else "CLEANED"
            parts = [f"[{mode}] targets={','.join(ttl_report.targets)}"]
            if ttl_report.run_stream_events is not None:
                parts.append(
                    f"events={ttl_report.run_stream_events.deleted_rows}"
                    f"(batches={ttl_report.run_stream_events.batches})"
                )
            if ttl_report.active_thread_runs is not None:
                parts.append(f"leases={ttl_report.active_thread_runs.deleted_rows}")
            if ttl_report.completed_jobs is not None:
                parts.append(f"completed_jobs={ttl_report.completed_jobs.deleted_rows}")
            if ttl_report.dead_letter_jobs is not None:
                parts.append(f"dead_letter_jobs={ttl_report.dead_letter_jobs.deleted_rows}")
            if ttl_report.rate_limit_buckets is not None:
                parts.append(f"rate_limit_buckets={ttl_report.rate_limit_buckets.deleted_rows}")
            if ttl_report.checkpoints is not None:
                parts.append(
                    f"checkpoints={ttl_report.checkpoints.deleted_checkpoints}"
                    f"(threads={len(ttl_report.checkpoints.pruned_threads)})"
                )
            print(" ".join(parts))
        return 0

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
