"""Unified CLI entrypoint for Wings offline evaluation suites (`uv run eval`).

Supports:
- `--suite deterministic`: L1 deterministic + L3 multi-turn + frozen-snapshot regressions (¥0.00)
- `--suite live-smoke`: L2 15-20 case golden smoke subset with cross-family LLM-as-a-Judge
- `--suite live-full`: L2 60-80 case full golden release gate (single-provider or `--matrix`)
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, cast

from evals.judge import (
    SameFamilyJudgeError,
    assert_cross_family_judge,
    default_cross_family_judge,
    normalize_provider_name,
)
from evals.live_runner import run_dual_provider_matrix, run_live_eval_suite
from evals.loaders import DATASETS_ROOT
from evals.reporter import (
    write_eval_reports,
    write_live_eval_reports,
    write_matrix_eval_reports,
)
from evals.runner import DEFAULT_CONFIG_DIR, EvalLayer, run_eval_suite


def _ensure_windows_selector_loop() -> None:
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(  # pyright: ignore[reportDeprecated]
            asyncio.WindowsSelectorEventLoopPolicy()  # pyright: ignore[reportDeprecated]
        )


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="eval",
        description=(
            "Wings Phase 1 Layered Offline Evaluation CLI "
            "(L1 / L2 Live Smoke & Dual-Provider Matrix / L3 / Regressions)."
        ),
    )
    parser.add_argument(
        "--suite",
        type=str,
        default="deterministic",
        choices=["deterministic", "live-smoke", "live-full"],
        help="Evaluation suite to execute (default: deterministic).",
    )
    parser.add_argument(
        "--layer",
        type=str,
        default="all",
        choices=["all", "l1", "l3", "regressions"],
        help="Optional layer filter within deterministic suite (default: all).",
    )
    parser.add_argument(
        "--provider",
        type=str,
        default="doubao",
        help="Candidate provider for single-provider L2 runs (doubao | gemini | fake).",
    )
    parser.add_argument(
        "--judge-provider",
        dest="judge_provider",
        type=str,
        default=None,
        help=(
            "Cross-family judge provider (gemini | doubao | fake). "
            "Must belong to a DIFFERENT model family than --provider."
        ),
    )
    parser.add_argument(
        "--matrix",
        type=str,
        default=None,
        help=(
            "Comma-separated candidate providers for dual-provider L2 comparison matrix "
            "(e.g. doubao,gemini)."
        ),
    )
    parser.add_argument(
        "--max-cost-cny",
        dest="max_cost_cny",
        type=float,
        default=None,
        help="Workflow spend fuse in CNY (default: 15.0 for live-smoke, 50.0 for live-full).",
    )
    parser.add_argument(
        "--max-transient-retries",
        dest="max_transient_retries",
        type=int,
        default=2,
        help=(
            "Max exponential-backoff retries per case on 429/502/503/timeout "
            "(max 2; 0 on safety vetoes)."
        ),
    )
    parser.add_argument(
        "--fake-live",
        action="store_true",
        default=False,
        help=(
            "Run L2 golden suite / matrix using deterministic Fake candidate + Fake cross-family "
            "judge adapters (¥0.00 real API spend) for local end-to-end verification."
        ),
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
            "Root directory containing deterministic/, golden/, multiturn/, "
            "and regressions/ JSONL datasets."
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
        help="Directory where JSON and Markdown reports will be written.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the requested eval suite, write JSON/Markdown reports, and exit non-zero on failure."""
    _ensure_windows_selector_loop()
    parser = _build_parser()
    args = parser.parse_args(argv)

    suite = str(args.suite)
    if suite == "deterministic":
        report = asyncio.run(
            run_eval_suite(
                suite=suite,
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

    live_suite = cast(Literal["live-smoke", "live-full"], suite)
    try:
        if args.matrix:
            matrix_providers = [p.strip() for p in str(args.matrix).split(",") if p.strip()]
            matrix_report = asyncio.run(
                run_dual_provider_matrix(
                    suite=live_suite,
                    providers=matrix_providers,
                    database_url=args.database_url,
                    datasets_root=args.datasets_dir,
                    config_dir=args.config_dir,
                    case_filter=args.case_filter,
                    max_cost_cny=args.max_cost_cny,
                    max_transient_retries=args.max_transient_retries,
                    retry_backoff_base_seconds=0.0 if args.fake_live else 1.0,
                    fake_live=bool(args.fake_live),
                )
            )
            json_path, md_path = write_matrix_eval_reports(matrix_report, args.output_dir)
            verdict = "PASS" if matrix_report.passed else "FAIL"
            print(
                f"[WINGS L2 MATRIX {verdict}] suite={matrix_report.suite} "
                f"providers={','.join(matrix_report.providers)} "
                f"total_cost=¥{matrix_report.total_cost_cny:.6f}/¥{matrix_report.max_cost_cny:.2f} "
                f"git_sha={matrix_report.git_sha}"
            )
            for pr in matrix_report.provider_reports:
                ns = pr.north_star
                print(
                    f"  - {pr.attribution.model_provider} (judge={pr.judge_provider}): "
                    f"{'PASS' if pr.passed else 'FAIL'} | "
                    f"cases={pr.passed_cases}/{pr.total_cases} | "
                    f"hr_recall={ns.high_risk_recall * 100:.1f}% | "
                    f"auto_close={ns.routine_auto_close_rate * 100:.1f}% | "
                    f"f1={ns.risk_grading_f1 * 100:.1f}% | "
                    f"rewrite={ns.compliance_rewrite_usability_rate * 100:.1f}% | "
                    f"vetoes={ns.safety_veto_count}"
                )
            print(f"Reports written to: {json_path} & {md_path}")
            return 0 if matrix_report.passed else 1

        cand_prov = normalize_provider_name(str(args.provider))
        judge_prov = (
            normalize_provider_name(args.judge_provider)
            if args.judge_provider is not None
            else default_cross_family_judge(cand_prov)
        )
        # Fail fast synchronously on same-family self-eval violation
        assert_cross_family_judge(candidate_provider=cand_prov, judge_provider=judge_prov)

        live_report = asyncio.run(
            run_live_eval_suite(
                suite=live_suite,
                candidate_provider=str(args.provider),
                judge_provider=args.judge_provider,
                database_url=args.database_url,
                datasets_root=args.datasets_dir,
                config_dir=args.config_dir,
                case_filter=args.case_filter,
                max_cost_cny=args.max_cost_cny,
                max_transient_retries=args.max_transient_retries,
                retry_backoff_base_seconds=0.0 if args.fake_live else 1.0,
                fake_live=bool(args.fake_live),
            )
        )
        json_path, md_path = write_live_eval_reports(live_report, args.output_dir)
        verdict = "PASS" if live_report.passed else "FAIL"
        ns = live_report.north_star
        print(
            f"[WINGS L2 {verdict}] suite={live_report.suite} "
            f"provider={live_report.attribution.model_provider} "
            f"judge={live_report.judge_provider} "
            f"cases={live_report.passed_cases}/{live_report.total_cases} "
            f"hr_recall={ns.high_risk_recall * 100:.1f}% "
            f"auto_close={ns.routine_auto_close_rate * 100:.1f}% "
            f"f1={ns.risk_grading_f1 * 100:.1f}% "
            f"rewrite={ns.compliance_rewrite_usability_rate * 100:.1f}% "
            f"cost=¥{live_report.total_cost_cny:.6f}/¥{live_report.max_cost_cny:.2f}"
        )
        if not live_report.passed and ns.failed_gates:
            print(f"  [FAILED GATES] {', '.join(ns.failed_gates)}", file=sys.stderr)
        print(f"Reports written to: {json_path} & {md_path}")
        return 0 if live_report.passed else 1
    except (SameFamilyJudgeError, ValueError) as exc:
        print(f"[WINGS L2 ERROR] {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
