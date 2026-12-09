"""Structured JSON & human-readable Markdown attribution reporters for offline Eval runs."""

from __future__ import annotations

import json
from pathlib import Path

from evals.schemas import EvalSuiteReport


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
