"""JSONL dataset loaders for L1 deterministic, L3 multi-turn, and frozen snapshot regressions."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from evals.schemas import (
    DeterministicEvalCase,
    GoldenEvalCase,
    MultiTurnEvalCase,
    RegressionEvalCase,
)

EVALS_ROOT = Path(__file__).resolve().parent
DATASETS_ROOT = EVALS_ROOT / "datasets"


def _load_jsonl_dir[ModelT: BaseModel](directory: Path, model_cls: type[ModelT]) -> list[ModelT]:
    if not directory.is_dir():
        return []
    items: list[ModelT] = []
    for path in sorted(directory.glob("*.jsonl")):
        for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = raw_line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            try:
                data = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON in {path.name}:{line_no}: {exc}") from exc
            items.append(model_cls.model_validate(data))
    return items


def load_deterministic_cases(
    datasets_root: Path = DATASETS_ROOT,
) -> list[DeterministicEvalCase]:
    """Load all L1 single-turn C-side and B-side deterministic eval cases from JSONL."""
    return _load_jsonl_dir(datasets_root / "deterministic", DeterministicEvalCase)


def load_multiturn_cases(
    datasets_root: Path = DATASETS_ROOT,
) -> list[MultiTurnEvalCase]:
    """Load all L3 scripted multi-turn Ticket replay scenarios from JSONL."""
    return _load_jsonl_dir(datasets_root / "multiturn", MultiTurnEvalCase)


def load_regression_cases(
    datasets_root: Path = DATASETS_ROOT,
) -> list[RegressionEvalCase]:
    """Load all frozen-tool-snapshot regression cases promoted into datasets/regressions/."""
    return _load_jsonl_dir(datasets_root / "regressions", RegressionEvalCase)


def load_golden_cases(
    datasets_root: Path = DATASETS_ROOT,
    *,
    smoke_only: bool = False,
) -> list[GoldenEvalCase]:
    """Load physically isolated 60-80 golden cases (or the 15-20 `smoke: true` subset)."""
    cases = _load_jsonl_dir(datasets_root / "golden", GoldenEvalCase)
    if smoke_only:
        return [c for c in cases if c.smoke]
    return cases
