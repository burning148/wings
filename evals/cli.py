"""Unified CLI entrypoint for Wings offline evaluation suites (`uv run eval`)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import cast

from evals.loaders import DATASETS_ROOT
from evals.reporter import write_eval_reports
from evals.runner import DEFAULT_CONFIG_DIR, EvalLayer, run_eval_suite


def _ensure_windows_selector_loop() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(  # pyright: ignore[reportDeprecated]
            asyncio.WindowsSelectorEventLoopPolicy()  # pyright: ignore[reportDeprecated]
        )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eval",
        description="Wings Phase 1 Layered Offline Evaluation CLI (L1 / L3 / Regressions).",
    )
    parser.add_argument(
        "--suite",
        type=str,
        default="deterministic",
        choices=["deterministic"],
        help="Evaluation suite to execute (default: deterministic).",
    )
    parser.add_argument(
        "--layer",
        type=str,
        default="all",
        choices=["all", "l1", "l3", "regressions"],
        help="Optional layer filter within the suite (default: all).",
    )
    parser.add_argument(
        "--case",
        dest="case_filter",
        type=str,
        default=None,
        help="Optional single case_id filter for targeted developer iteration.",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help=(
            "PostgreSQL wings_eval database URL "
            "(defaults to WINGS_EVAL_DATABASE_URL / EVAL_DATABASE_URL)."
        ),
    )
    parser.add_argument(
        "--datasets-dir",
        type=Path,
        default=DATASETS_ROOT,
        help=(
            "Root directory containing deterministic/, multiturn/, and regressions/ JSONL datasets."
        ),
    )
    parser.add_argument(
        "--config-dir",
        type=Path,
        default=DEFAULT_CONFIG_DIR,
        help="Path to Wings config/ directory (prompts, compliance_rules, pricing, routing).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("evals/reports/latest"),
        help="Directory where report.json and report.md will be written.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the eval suite, write JSON/Markdown reports, and exit non-zero on failure."""
    _ensure_windows_selector_loop()
    parser = _build_parser()
    args = parser.parse_args(argv)

    report = asyncio.run(
        run_eval_suite(
            suite=str(args.suite),
            database_url=args.database_url,
            layer=cast(EvalLayer, args.layer),
            case_filter=args.case_filter,
            datasets_root=args.datasets_dir,
            config_dir=args.config_dir,
        )
    )

    json_path, md_path = write_eval_reports(report, args.output_dir)

    verdict = "PASS" if report.passed else "FAIL"
    print(
        f"[WINGS EVAL {verdict}] suite={report.suite} layer={report.layer} "
        f"cases={report.passed_cases}/{report.total_cases} "
        f"duration={report.total_duration_ms}ms "
        f"git_sha={report.attribution.git_sha} "
        f"rule_set={report.attribution.rule_set_version}"
    )
    for gate, counts in report.gate_counts.items():
        rate = report.gate_pass_rates.get(gate, 0.0) * 100.0
        print(f"  - {gate}: {counts['passed']}/{counts['total']} ({rate:.1f}%)")
    if not report.passed:
        for case in report.cases:
            if not case.passed:
                reason = case.error or "; ".join(
                    f"{a.gate}: {a.detail}" for a in case.assertions if not a.passed
                )
                print(f"  [FAIL] {case.case_id}: {reason}", file=sys.stderr)
    print(f"Reports written to: {json_path} & {md_path}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
