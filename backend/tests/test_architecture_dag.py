"""AST-based module DAG and forbidden external dependency guard (ADR-0001 / ADR-0002 / ADR-0005)."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

WINGS_ROOT = Path(__file__).resolve().parents[1] / "src" / "wings"

ALLOWED_INTERNAL_IMPORTS: dict[str, frozenset[str]] = {
    "shared": frozenset(),
    "compliance_knowledge": frozenset({"shared"}),
    "model_gateway": frozenset({"shared"}),
    "intake_and_guard": frozenset({"shared", "compliance_knowledge"}),
    "domain_ledger": frozenset({"shared", "platform"}),
    "delivery_and_audit": frozenset({"shared"}),
    "platform": frozenset(
        {
            "shared",
            "compliance_knowledge",
            "model_gateway",
            "delivery_and_audit",
        }
    ),
    "verticals": frozenset(
        {
            "shared",
            "platform",
            "domain_ledger",
            "compliance_knowledge",
            "model_gateway",
            "intake_and_guard",
            "delivery_and_audit",
        }
    ),
    "api": frozenset(
        {
            "shared",
            "platform",
            "verticals",
            "compliance_knowledge",
            "model_gateway",
            "intake_and_guard",
            "domain_ledger",
            "delivery_and_audit",
        }
    ),
}

DB_EXTERNAL_PREFIXES: frozenset[str] = frozenset(
    {"sqlalchemy", "psycopg", "psycopg2", "asyncpg", "alembic", "sqlmodel"}
)
HTTP_EXTERNAL_PREFIXES: frozenset[str] = frozenset({"fastapi", "starlette"})
THIN_API_SUBPACKAGES: frozenset[str] = frozenset({"routes", "workspace", "intake"})
THIN_API_MODULES: frozenset[str] = frozenset({"auth.py"})
LLM_EXTERNAL_PREFIXES: frozenset[str] = frozenset(
    {
        "langchain",
        "langchain_core",
        "langchain_openai",
        "langchain_google_genai",
        "langchain_anthropic",
        "langgraph",
        "openai",
        "anthropic",
        "google",
        "litellm",
    }
)

FORBIDDEN_EXTERNAL_IMPORTS: dict[str, frozenset[str]] = {
    "shared": DB_EXTERNAL_PREFIXES | LLM_EXTERNAL_PREFIXES,
    "model_gateway": DB_EXTERNAL_PREFIXES,
    "platform": HTTP_EXTERNAL_PREFIXES,
}


@dataclass(frozen=True)
class ImportViolation:
    file_path: Path
    source_module: str
    imported: str
    reason: str


def _resolve_relative_import(
    file_path: Path,
    package_root: Path,
    level: int,
    module: str | None,
) -> str:
    rel = file_path.relative_to(package_root)
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    # Current package parts under wings
    pkg_parts = ["wings", *parts[:-1]] if parts else ["wings"]
    if file_path.name == "__init__.py":
        pkg_parts = ["wings", *parts]
    trim = level - 1
    base = pkg_parts[:-trim] if trim > 0 else pkg_parts
    if module:
        return ".".join([*base, module])
    return ".".join(base)


def _extract_imports(file_path: Path, package_root: Path) -> list[str]:
    source = file_path.read_text(encoding="utf-8")
    tree = ast.parse(source, filename=str(file_path))
    imports: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                resolved = _resolve_relative_import(
                    file_path, package_root, node.level, node.module
                )
                if resolved == "wings":
                    for alias in node.names:
                        imports.append(f"wings.{alias.name}")
                else:
                    imports.append(resolved)
            elif node.module is not None:
                if node.module == "wings":
                    for alias in node.names:
                        imports.append(f"wings.{alias.name}")
                else:
                    imports.append(node.module)
    return imports


def check_architecture_dag(wings_root: Path) -> list[ImportViolation]:
    """Scan all Python files under wings_root and return any DAG or boundary violations."""
    violations: list[ImportViolation] = []

    for child in sorted(wings_root.iterdir()):
        if (
            child.is_dir()
            and not child.name.startswith("_")
            and child.name != "__pycache__"
            and child.name not in ALLOWED_INTERNAL_IMPORTS
        ):
            violations.append(
                ImportViolation(
                    file_path=child,
                    source_module=child.name,
                    imported=child.name,
                    reason=f"Unregistered top-level package 'wings.{child.name}' not in DAG",
                )
            )

    for py_file in sorted(wings_root.rglob("*.py")):
        rel_parts = py_file.relative_to(wings_root).parts
        if len(rel_parts) < 2:
            # Top-level wings/__init__.py
            continue
        source_module = rel_parts[0]
        if source_module not in ALLOWED_INTERNAL_IMPORTS:
            continue

        allowed_internal = ALLOWED_INTERNAL_IMPORTS[source_module]
        forbidden_external = FORBIDDEN_EXTERNAL_IMPORTS.get(source_module, frozenset())
        if source_module == "api" and (
            (len(rel_parts) >= 3 and rel_parts[1] in THIN_API_SUBPACKAGES)
            or (len(rel_parts) == 2 and rel_parts[1] in THIN_API_MODULES)
        ):
            forbidden_external = forbidden_external | DB_EXTERNAL_PREFIXES
        source_vertical = (
            rel_parts[1]
            if source_module == "verticals"
            and len(rel_parts) >= 3
            and not rel_parts[1].startswith("_")
            else None
        )

        for imp in _extract_imports(py_file, wings_root):
            top = imp.split(".")[0]
            if top == "wings":
                segments = imp.split(".")
                if len(segments) >= 2:
                    target_module = segments[1]
                    if target_module != source_module and target_module not in allowed_internal:
                        violations.append(
                            ImportViolation(
                                file_path=py_file,
                                source_module=source_module,
                                imported=imp,
                                reason=(
                                    f"Forbidden internal import: 'wings.{source_module}' "
                                    f"must not depend on 'wings.{target_module}'"
                                ),
                            )
                        )
                    elif (
                        source_vertical is not None
                        and target_module == "verticals"
                        and len(segments) >= 3
                        and segments[2] != source_vertical
                    ):
                        violations.append(
                            ImportViolation(
                                file_path=py_file,
                                source_module=f"verticals.{source_vertical}",
                                imported=imp,
                                reason=(
                                    f"Forbidden cross-vertical import: "
                                    f"'wings.verticals.{source_vertical}' "
                                    f"must not depend on 'wings.verticals.{segments[2]}'"
                                ),
                            )
                        )
            elif top in forbidden_external:
                violations.append(
                    ImportViolation(
                        file_path=py_file,
                        source_module=source_module,
                        imported=imp,
                        reason=(
                            f"Forbidden external dependency: 'wings.{source_module}' "
                            f"must not import '{top}'"
                        ),
                    )
                )

    return violations


def test_wings_codebase_conforms_to_strict_module_dag() -> None:
    assert not (WINGS_ROOT / "agent_workflow").exists(), (
        "legacy agent_workflow package must remain deleted"
    )
    assert not (WINGS_ROOT / "api" / "services").exists(), (
        "legacy api/services package must remain deleted"
    )
    violations = check_architecture_dag(WINGS_ROOT)
    assert violations == [], "Module DAG violations detected:\n" + "\n".join(
        f"  {v.file_path}: {v.reason} ({v.imported})" for v in violations
    )


def test_dag_guard_detects_forbidden_internal_and_external_edges(tmp_path: Path) -> None:
    fake_root = tmp_path / "wings"
    for module in ALLOWED_INTERNAL_IMPORTS:
        (fake_root / module).mkdir(parents=True)
        (fake_root / module / "__init__.py").write_text("", encoding="utf-8")

    # 1. domain_ledger importing delivery_and_audit
    (fake_root / "domain_ledger" / "bad.py").write_text(
        "from wings.delivery_and_audit import something\n", encoding="utf-8"
    )
    # 2. delivery_and_audit importing domain_ledger via relative import
    (fake_root / "delivery_and_audit" / "bad_rel.py").write_text(
        "from ..domain_ledger import repo\n", encoding="utf-8"
    )
    # 3. model_gateway importing sqlalchemy (DB forbidden)
    (fake_root / "model_gateway" / "bad_db.py").write_text("import sqlalchemy\n", encoding="utf-8")
    # 4. shared importing langchain and api
    (fake_root / "shared" / "bad_shared.py").write_text(
        "from langchain_core.messages import HumanMessage\nimport wings.api.app\n",
        encoding="utf-8",
    )
    # 5. compliance_knowledge importing intake_and_guard (reverse edge)
    (fake_root / "compliance_knowledge" / "bad_rev.py").write_text(
        "from wings.intake_and_guard import guard\n", encoding="utf-8"
    )

    violations = check_architecture_dag(fake_root)
    violated_pairs = {(v.source_module, v.imported) for v in violations}

    assert ("domain_ledger", "wings.delivery_and_audit") in violated_pairs
    assert ("delivery_and_audit", "wings.domain_ledger") in violated_pairs
    assert ("model_gateway", "sqlalchemy") in violated_pairs
    assert ("shared", "langchain_core.messages") in violated_pairs
    assert ("shared", "wings.api.app") in violated_pairs
    assert ("compliance_knowledge", "wings.intake_and_guard") in violated_pairs
    assert len(violations) == 6


def test_dag_guard_enforces_adr0008_platform_vertical_and_thin_api_boundaries(
    tmp_path: Path,
) -> None:
    fake_root = tmp_path / "wings"
    for module in ALLOWED_INTERNAL_IMPORTS:
        (fake_root / module).mkdir(parents=True)
        (fake_root / module / "__init__.py").write_text("", encoding="utf-8")

    (fake_root / "verticals" / "tickets").mkdir(parents=True)
    (fake_root / "verticals" / "tickets" / "__init__.py").write_text("", encoding="utf-8")
    (fake_root / "verticals" / "compliance_reviews").mkdir(parents=True)
    (fake_root / "verticals" / "compliance_reviews" / "__init__.py").write_text(
        "", encoding="utf-8"
    )
    (fake_root / "api" / "workspace").mkdir(parents=True)
    (fake_root / "api" / "workspace" / "__init__.py").write_text("", encoding="utf-8")

    # 1. platform importing domain_ledger
    (fake_root / "platform" / "bad_ledger.py").write_text(
        "from wings.domain_ledger import Ticket\n", encoding="utf-8"
    )
    # 2. platform importing fastapi
    (fake_root / "platform" / "bad_http.py").write_text(
        "from fastapi import HTTPException\n", encoding="utf-8"
    )
    # 3. verticals/tickets importing verticals/compliance_reviews
    (fake_root / "verticals" / "tickets" / "bad_cross.py").write_text(
        "from wings.verticals.compliance_reviews import flow\n", encoding="utf-8"
    )
    # 4. verticals/tickets importing api
    (fake_root / "verticals" / "tickets" / "bad_api.py").write_text(
        "from wings.api import schemas\n", encoding="utf-8"
    )
    # 5. thin api/workspace importing sqlalchemy
    (fake_root / "api" / "workspace" / "bad_db.py").write_text(
        "from sqlalchemy import select\n", encoding="utf-8"
    )

    violations = check_architecture_dag(fake_root)
    violated_pairs = {(v.source_module, v.imported) for v in violations}

    assert ("platform", "wings.domain_ledger") in violated_pairs
    assert ("platform", "fastapi") in violated_pairs
    assert ("verticals.tickets", "wings.verticals.compliance_reviews") in violated_pairs
    assert ("verticals", "wings.api") in violated_pairs
    assert ("api", "sqlalchemy") in violated_pairs
    assert len(violations) == 5
