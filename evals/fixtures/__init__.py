"""物理隔离的 Eval 评测数据夹具（与 Demo 沙箱预置数据严格互不重叠）。"""

from evals.fixtures.eval_seed import (
    EVAL_ANCHOR_DATE,
    EVAL_ANCHOR_NOW,
    EVAL_FIXTURE_VERSION,
    EVAL_SYNTHETIC_PII_TOKENS,
    EvalSeedSummary,
    build_eval_seed_objects,
    reset_eval_ledger,
)

__all__ = [
    "EVAL_ANCHOR_DATE",
    "EVAL_ANCHOR_NOW",
    "EVAL_FIXTURE_VERSION",
    "EVAL_SYNTHETIC_PII_TOKENS",
    "EvalSeedSummary",
    "build_eval_seed_objects",
    "reset_eval_ledger",
]
