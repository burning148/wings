"""Deterministic OpenAPI 3.1 exporter and zero-drift checker for Wings backend."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

from wings.api.app import create_app
from wings.api.config import AppSettings

DEFAULT_OUTPUT_PATH = (
    Path(__file__).resolve().parents[2] / "frontend" / "src" / "api" / "openapi.json"
)


def render_openapi_json() -> str:
    """Generate deterministic, LF-terminated OpenAPI 3.1 JSON from the FastAPI app."""
    app = create_app(
        AppSettings(
            app_env="local",
            demo_access_token=None,
            frontend_dist_dir=None,
            use_fake_provider=True,
        )
    )
    schema = app.openapi()
    return json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Export or verify Wings OpenAPI 3.1 schema")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Destination path for openapi.json",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Fail with exit code 1 if the committed openapi.json differs from backend schema",
    )
    args = parser.parse_args(argv)

    rendered = render_openapi_json()
    output_path: Path = args.output

    if args.check:
        if not output_path.is_file():
            print(f"ERROR: OpenAPI schema file not found: {output_path}", file=sys.stderr)
            return 1
        existing = output_path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if existing != rendered:
            print(
                f"ERROR: OpenAPI schema drift detected in {output_path}. "
                "Re-run backend/scripts/export_openapi.py and frontend npm run api:generate.",
                file=sys.stderr,
            )
            return 1
        print(f"OK: {output_path} matches backend OpenAPI 3.1 schema (zero drift).")
        return 0

    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(rendered)
    print(f"Wrote deterministic OpenAPI 3.1 schema to {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
