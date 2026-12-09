"""Thin console launcher for `eval` CLI without coupling the runtime image to `evals/`."""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import cast


def _resolve_repo_root() -> Path:
    # backend/src/wings/api/eval_cli.py -> parents[4] is monorepo root
    return Path(__file__).resolve().parents[4]


def main(argv: Sequence[str] | None = None) -> int:
    """Delegate `uv run eval ...` directly to `<repo_root>/evals/cli.py:main`."""
    repo_root = _resolve_repo_root()
    evals_dir = repo_root / "evals"
    if not evals_dir.is_dir():
        print(
            f"ERROR: evals/ directory not found at '{evals_dir}'. "
            "Run `uv run eval` from a repository checkout.",
            file=sys.stderr,
        )
        return 2

    repo_root_str = str(repo_root)
    if repo_root_str not in sys.path:
        sys.path.insert(0, repo_root_str)

    cli_mod = importlib.import_module("evals.cli")
    cli_main = cast(Callable[[Sequence[str] | None], int], cli_mod.main)
    return cli_main(argv)


if __name__ == "__main__":
    raise SystemExit(main())
