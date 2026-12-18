"""Wings operator & maintenance CLI (`wings maintenance prune-checkpoints ...`)."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence

from wings.api.config import AppSettings
from wings.platform.agent_runtime import prune_expired_checkpoints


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
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint registered as `wings = 'wings.api.cli:main'`."""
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

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
