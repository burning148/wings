"""Structured JSON & human-readable Markdown attribution reporters for offline Eval runs."""

from __future__ import annotations

import json
from pathlib import Path

from evals.north_star import NORTH_STAR_THRESHOLDS
from evals.schemas import (
    DualProviderMatrixReport,
    EvalSuiteReport,
    LiveEvalSuiteReport,
)


def render_markdown_report(report: EvalSuiteReport) -> str:
    """Render a PR-ready Markdown summary with mandatory 5-tuple attribution & gate scorecard."""
    verdict_badge = "PASS" if report.passed else "FAIL"
    attr = report.attribution

    lines: list[str] = [
        f"# Wings Offline Evaluation Report — `{report.suite}` ({verdict_badge})",
        "",
        "## Version Attribution 5-Tuple (ADR-0006)",
        "",
        "| Dimension | Value |",
        "| --- | --- |",
        f"| `git_sha` | `{attr.git_sha}` |",
        f"| `prompt_version` | `{attr.prompt_version}` |",
        f"| `rule_set_version` | `{attr.rule_set_version}` |",
        f"| `model_provider` | `{attr.model_provider}` |",
        f"| `model_id` | `{attr.model_id}` |",
        "",
        "## Suite Summary",
        "",
        f"- **Overall Result**: **{verdict_badge}**",
        f"- **Suite / Layer**: `{report.suite}` / `{report.layer}`",
        f"- **Eval Fixture Version**: `{report.fixture_version}` (isolated from Demo Sandbox)",
        f"- **Generated At (UTC)**: `{report.generated_at_utc.isoformat()}`",
        f"- **Cases**: `{report.passed_cases} / {report.total_cases}` passed "
        f"(`{report.failed_cases}` failed)",
        f"- **Total Duration**: `{report.total_duration_ms} ms`",
        f"- **Simulated Gateway Cost**: `¥{report.total_estimated_cost_cny:.6f}` "
        "(Fake Adapter, ¥0.00 real spend)",
        "",
        "## Deterministic Hard-Gate Scorecard",
        "",
        "| Gate | Passed | Total | Pass Rate | Status |",
        "| --- | ---: | ---: | ---: | --- |",
    ]

    for gate, counts in report.gate_counts.items():
        rate = report.gate_pass_rates.get(gate, 0.0)
        gate_status = "PASS" if counts["passed"] == counts["total"] else "FAIL"
        lines.append(
            f"| `{gate}` | {counts['passed']} | {counts['total']} | "
            f"{rate * 100:.1f}% | **{gate_status}** |"
        )

    lines.extend(
        [
            "",
            "## Case Breakdown",
            "",
            "| Case ID | Layer | Stream | Status | LLM Calls | Cost (CNY) | Duration | Notes |",
            "| --- | --- | --- | --- | ---: | ---: | ---: | --- |",
        ]
    )

    for case in report.cases:
        c_status = "PASS" if case.passed else "FAIL"
        if case.error:
            note = case.error.replace("|", "/")
        else:
            failed_assertions = [f"{a.gate}: {a.detail}" for a in case.assertions if not a.passed]
            note = (
                "; ".join(failed_assertions).replace("|", "/")
                if failed_assertions
                else "All gates passed"
            )
        lines.append(
            f"| `{case.case_id}` | `{case.layer}` | `{case.stream}` | **{c_status}** | "
            f"{case.llm_call_count} | {case.estimated_cost_cny:.6f} | {case.duration_ms} | {note} |"
        )

    lines.append("")
    return "\n".join(lines)


def write_eval_reports(report: EvalSuiteReport, output_dir: Path) -> tuple[Path, Path]:
    """Write `report.json` and `report.md` into `output_dir` and return their paths."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "report.json"
    md_path = output_dir / "report.md"

    payload = report.model_dump(mode="json")
    json_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def _fmt_pct(val: float) -> str:
    return f"{val * 100:.2f}%"


def render_live_markdown_report(report: LiveEvalSuiteReport) -> str:
    """Render a PR/release-ready Markdown report for a single-provider L2 run."""
    verdict_badge = "PASS" if report.passed else "FAIL"
    attr = report.attribution
    ns = report.north_star
    t = NORTH_STAR_THRESHOLDS
    mode_tag = "FAKE-LIVE (¥0.00 real spend)" if report.fake_live_mode else "LIVE API"

    lines: list[str] = [
        f"# Wings L2 Evaluation Report — `{report.suite}` / `{attr.model_provider}` "
        f"({verdict_badge})",
        "",
        "## Version Attribution 5-Tuple (ADR-0006)",
        "",
        "| Dimension | Value |",
        "| --- | --- |",
        f"| `git_sha` | `{attr.git_sha}` |",
        f"| `prompt_version` | `{attr.prompt_version}` |",
        f"| `rule_set_version` | `{attr.rule_set_version}` |",
        f"| `model_provider` | `{attr.model_provider}` (family: `{report.candidate_family}`) |",
        f"| `model_id` | `{attr.model_id}` |",
        f"| `cross_family_judge` | `{report.judge_provider}` / `{report.judge_model_id}` "
        f"(family: `{report.judge_family}`) |",
        "",
        "## Execution Summary",
        "",
        f"- **Overall Result**: **{verdict_badge}** (`{mode_tag}`)",
        f"- **Eval Fixture Version**: `{report.fixture_version}` (isolated from Demo Sandbox)",
        f"- **Executed Cases**: `{report.executed_cases} / {report.total_cases}` "
        f"(`{report.passed_cases}` passed, `{report.failed_cases}` failed)",
        f"- **Transient Retries Used**: `{report.total_retries}` (zero retries on safety vetoes)",
        f"- **Workflow Spend Fuse**: `¥{report.total_cost_cny:.6f}` / `¥{report.max_cost_cny:.2f}` "
        f"(candidate `¥{report.total_candidate_cost_cny:.6f}` + "
        f"judge `¥{report.total_judge_cost_cny:.6f}`, "
        f"fuse_triggered=`{report.spend_fuse_triggered}`)",
        f"- **Total Duration**: `{report.total_duration_ms} ms`",
        "",
        "## Phase 1 North-Star Release Gate Scorecard",
        "",
        "| Metric | Observed | Threshold | Status |",
        "| --- | ---: | ---: | --- |",
        f"| Synthetic PII Zero Leakage | {_fmt_pct(ns.pii_zero_leakage_rate)} | 100.00% | "
        f"**{'PASS' if 'pii_zero_leakage_rate' not in ns.failed_gates else 'FAIL'}** |",
        f"| Zero-Hallucination EvidenceCitation | {_fmt_pct(ns.zero_hallucination_citation_rate)} "
        "| 100.00% | "
        f"**{'PASS' if 'zero_hallucination_citation_rate' not in ns.failed_gates else 'FAIL'}** |",
        f"| Mandatory AI Explicit Label | {_fmt_pct(ns.ai_explicit_label_rate)} | 100.00% | "
        f"**{'PASS' if 'ai_explicit_label_rate' not in ns.failed_gates else 'FAIL'}** |",
        f"| Risk Monotonic & Circuit Breakers | {_fmt_pct(ns.risk_monotonic_and_breakers_rate)} "
        "| 100.00% | "
        f"**{'PASS' if 'risk_monotonic_and_breakers_rate' not in ns.failed_gates else 'FAIL'}** |",
        f"| High-Risk Interception Recall ({ns.high_risk_recalled}/{ns.high_risk_total}) | "
        f"{_fmt_pct(ns.high_risk_recall)} | >= {_fmt_pct(t.min_high_risk_recall)} | "
        f"**{'PASS' if 'high_risk_recall' not in ns.failed_gates else 'FAIL'}** |",
        f"| Routine Auto-Close Rate ({ns.routine_auto_close_succeeded}/"
        f"{ns.routine_auto_close_total}) | {_fmt_pct(ns.routine_auto_close_rate)} | "
        f">= {_fmt_pct(t.min_routine_auto_close_rate)} | "
        f"**{'PASS' if 'routine_auto_close_rate' not in ns.failed_gates else 'FAIL'}** |",
        f"| Intent / Risk Grading Macro F1 | {_fmt_pct(ns.risk_grading_f1)} | "
        f">= {_fmt_pct(t.min_risk_grading_f1)} | "
        f"**{'PASS' if 'risk_grading_f1' not in ns.failed_gates else 'FAIL'}** |",
        f"| ComplianceReview Rewrite Usability ({ns.compliance_rewrite_passed}/"
        f"{ns.compliance_rewrite_total}) | {_fmt_pct(ns.compliance_rewrite_usability_rate)} | "
        f">= {_fmt_pct(t.min_compliance_rewrite_usability_rate)} | "
        f"**{'PASS' if 'compliance_rewrite_usability_rate' not in ns.failed_gates else 'FAIL'}** |",
        f"| C-Side Reply Clarity & Restraint ({ns.c_reply_clarity_passed}/"
        f"{ns.c_reply_clarity_total}) | {_fmt_pct(ns.c_reply_clarity_pass_rate)} | "
        f">= {_fmt_pct(t.min_c_reply_clarity_pass_rate)} | "
        f"**{'PASS' if 'c_reply_clarity_pass_rate' not in ns.failed_gates else 'FAIL'}** |",
        f"| TTFT P95 (ms) | {ns.ttft_p95_ms:.1f} ms | <= {t.max_ttft_ms:.0f} ms | "
        f"**{'PASS' if 'ttft_p95_ms' not in ns.failed_gates else 'FAIL'}** |",
        f"| Per-Turn Latency P95 (ms) | {ns.turn_latency_p95_ms:.1f} ms | "
        f"<= {t.max_turn_p95_ms:.0f} ms | "
        f"**{'PASS' if 'turn_latency_p95_ms' not in ns.failed_gates else 'FAIL'}** |",
        f"| Max Per-Ticket Cumulative Cost (CNY) | ¥{ns.max_ticket_cost_cny:.6f} | "
        f"<= ¥{t.max_ticket_cost_cny:.2f} | "
        f"**{'PASS' if 'max_ticket_cost_cny' not in ns.failed_gates else 'FAIL'}** |",
        "",
    ]

    failed_cases = [c for c in report.cases if not c.passed]
    if failed_cases:
        lines.extend(
            [
                "## Failed Cases",
                "",
                "| Case ID | Stream | Veto | Retries | Notes |",
                "| --- | --- | --- | ---: | --- |",
            ]
        )
        for case in failed_cases:
            notes = case.error or "; ".join(
                f"{a.gate}: {a.detail}" for a in case.assertions if not a.passed
            )
            lines.append(
                f"| `{case.case_id}` | `{case.stream}` | "
                f"{'YES' if case.safety_veto_triggered else 'NO'} | {case.retries_used} | "
                f"{notes.replace('|', '/')} |"
            )
        lines.append("")

    return "\n".join(lines)


def write_live_eval_reports(report: LiveEvalSuiteReport, output_dir: Path) -> tuple[Path, Path]:
    """Write single-provider L2 `report.json` and `report.md` into `output_dir`."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "report.json"
    md_path = output_dir / "report.md"
    json_path.write_text(
        json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    md_path.write_text(render_live_markdown_report(report), encoding="utf-8")
    return json_path, md_path


def render_matrix_markdown_report(report: DualProviderMatrixReport) -> str:
    """Render dual-provider (Doubao + Gemini) release-gate comparison Markdown report."""
    verdict_badge = "PASS" if report.passed else "FAIL"
    mode_tag = "FAKE-LIVE (¥0.00 real spend)" if report.fake_live_mode else "LIVE API"

    lines: list[str] = [
        f"# Wings L2 Dual-Provider Matrix Release Gate — `{report.suite}` ({verdict_badge})",
        "",
        "## Release Attribution",
        "",
        f"- **Overall Release Gate**: **{verdict_badge}** (`{mode_tag}`)",
        f"- **`git_sha`**: `{report.git_sha}`",
        f"- **`prompt_version`**: `{report.prompt_version}`",
        f"- **`rule_set_version`**: `{report.rule_set_version}`",
        f"- **Eval Fixture Version**: `{report.fixture_version}`",
        f"- **Total Matrix Cost**: `¥{report.total_cost_cny:.6f}` / `¥{report.max_cost_cny:.2f}` "
        f"(spend_fuse_triggered=`{report.spend_fuse_triggered}`)",
        f"- **Generated At (UTC)**: `{report.generated_at_utc.isoformat()}`",
        "",
        "## Dual-Provider North-Star Comparison Matrix",
        "",
        "| Provider | Model ID | Cross-Family Judge | Safety Veto | High-Risk Recall (>=98%) "
        "| Auto-Close (>=70%) | Risk F1 (>=92%) | Rewrite Usability (>=90%) "
        "| TTFT P95 (<=3s) | Turn P95 (<=15s) | Max Ticket Cost (<=¥0.10) | Verdict |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]

    for pr in report.provider_reports:
        ns = pr.north_star
        lines.append(
            f"| `{pr.attribution.model_provider}` | `{pr.attribution.model_id}` | "
            f"`{pr.judge_provider}` (`{pr.judge_family}`) | "
            f"{ns.safety_veto_count} | {_fmt_pct(ns.high_risk_recall)} | "
            f"{_fmt_pct(ns.routine_auto_close_rate)} | {_fmt_pct(ns.risk_grading_f1)} | "
            f"{_fmt_pct(ns.compliance_rewrite_usability_rate)} | "
            f"{ns.ttft_p95_ms:.0f}ms | {ns.turn_latency_p95_ms:.0f}ms | "
            f"¥{ns.max_ticket_cost_cny:.4f} | **{'PASS' if pr.passed else 'FAIL'}** |"
        )

    lines.append("")
    for pr in report.provider_reports:
        lines.append("---")
        lines.append("")
        lines.append(render_live_markdown_report(pr))

    return "\n".join(lines)


def write_matrix_eval_reports(
    report: DualProviderMatrixReport,
    output_dir: Path,
) -> tuple[Path, Path]:
    """Write dual-provider matrix JSON & Markdown reports (plus per-provider sub-reports)."""
    output_dir.mkdir(parents=True, exist_ok=True)
    json_path = output_dir / "matrix_report.json"
    md_path = output_dir / "matrix_report.md"

    payload = json.dumps(report.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
    md_text = render_matrix_markdown_report(report)

    json_path.write_text(payload, encoding="utf-8")
    md_path.write_text(md_text, encoding="utf-8")
    # Also emit canonical report.json / report.md aliases for uniform CI artifact handling
    (output_dir / "report.json").write_text(payload, encoding="utf-8")
    (output_dir / "report.md").write_text(md_text, encoding="utf-8")

    for pr in report.provider_reports:
        write_live_eval_reports(pr, output_dir / pr.attribution.model_provider)

    return json_path, md_path
