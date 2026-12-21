"""用于 L1 确定性、L3 多轮对话与冻结快照回归测试的 JSONL 数据集加载器。"""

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
    """从 JSONL 加载全部 L1 单轮 C 端与 B 端确定性评测用例。"""
    return _load_jsonl_dir(datasets_root / "deterministic", DeterministicEvalCase)


def load_multiturn_cases(
    datasets_root: Path = DATASETS_ROOT,
) -> list[MultiTurnEvalCase]:
    """从 JSONL 加载全部 L3 脚本化多轮服务工单重放场景。"""
    return _load_jsonl_dir(datasets_root / "multiturn", MultiTurnEvalCase)


def load_regression_cases(
    datasets_root: Path = DATASETS_ROOT,
) -> list[RegressionEvalCase]:
    """加载晋升至 datasets/regressions/ 的全部冻结工具快照回归用例。"""
    return _load_jsonl_dir(datasets_root / "regressions", RegressionEvalCase)


def load_golden_cases(
    datasets_root: Path = DATASETS_ROOT,
    *,
    smoke_only: bool = False,
) -> list[GoldenEvalCase]:
    """加载物理隔离的 60-80 条黄金用例（或 15-20 条 `smoke: true` 子集）。"""
    cases = _load_jsonl_dir(datasets_root / "golden", GoldenEvalCase)
    if smoke_only:
        return [c for c in cases if c.smoke]
    return cases
