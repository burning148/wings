"""Git-versioned YAML ComplianceRule catalog loader and deterministic fingerprinting."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, cast

import yaml

from wings.compliance_knowledge.schemas import ComplianceRuleCatalog, ComplianceRuleSpec
from wings.shared import ConfigurationError

DEFAULT_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"


def resolve_rules_dir(config_dir: Path | None = None) -> Path:
    """Resolve the directory holding Git-versioned ComplianceRule YAML files."""
    base_dir = config_dir if config_dir is not None else DEFAULT_CONFIG_DIR
    return base_dir / "compliance_rules"


def load_compliance_rule_catalog(config_dir: Path | None = None) -> ComplianceRuleCatalog:
    """Load, validate, and fingerprint all YAML rule files under config/compliance_rules/."""
    rules_dir = resolve_rules_dir(config_dir)
    if not rules_dir.is_dir():
        raise ConfigurationError(
            f"Compliance rules directory not found: {rules_dir}",
            details={"rules_dir": str(rules_dir)},
        )

    yaml_files = sorted(
        p for p in rules_dir.iterdir() if p.is_file() and p.suffix.lower() in (".yaml", ".yml")
    )
    if not yaml_files:
        raise ConfigurationError(
            f"No ComplianceRule YAML files found under {rules_dir}",
            details={"rules_dir": str(rules_dir)},
        )

    catalog_versions: set[str] = set()
    rules: list[ComplianceRuleSpec] = []
    seen_refs: set[str] = set()

    for yaml_path in yaml_files:
        try:
            raw: Any = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        except yaml.YAMLError as exc:
            raise ConfigurationError(
                f"Invalid YAML in {yaml_path.name}: {exc}",
                details={"file": str(yaml_path)},
            ) from exc

        if not isinstance(raw, dict):
            raise ConfigurationError(
                f"ComplianceRule catalog file {yaml_path.name} must contain a mapping",
                details={"file": str(yaml_path)},
            )
        doc = cast(dict[str, Any], raw)

        version_val = doc.get("catalog_version")
        if isinstance(version_val, str) and version_val.strip():
            catalog_versions.add(version_val.strip())

        raw_rules = doc.get("rules")
        if not isinstance(raw_rules, list):
            raise ConfigurationError(
                f"ComplianceRule file {yaml_path.name} missing 'rules' list",
                details={"file": str(yaml_path)},
            )

        for index, raw_item in enumerate(cast(list[Any], raw_rules)):
            try:
                spec = ComplianceRuleSpec.model_validate(raw_item)
            except Exception as exc:
                raise ConfigurationError(
                    f"Invalid ComplianceRule entry #{index} in {yaml_path.name}: {exc}",
                    details={"file": str(yaml_path), "index": index},
                ) from exc

            if spec.rule_ref in seen_refs:
                raise ConfigurationError(
                    f"Duplicate ComplianceRule '{spec.rule_ref}' across catalog files",
                    details={"rule_ref": spec.rule_ref, "file": str(yaml_path)},
                )
            seen_refs.add(spec.rule_ref)
            rules.append(spec)

    if not rules:
        raise ConfigurationError(
            f"ComplianceRule catalog under {rules_dir} defines zero rules",
            details={"rules_dir": str(rules_dir)},
        )

    sorted_rules = sorted(rules, key=lambda item: (item.rule_code, item.version))
    catalog_version = sorted(catalog_versions)[-1] if catalog_versions else "unversioned"

    canonical_payload = json.dumps(
        [rule.model_dump(mode="json") for rule in sorted_rules],
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()[:8]
    rule_set_version = f"{catalog_version}@{digest}"

    return ComplianceRuleCatalog(
        catalog_version=catalog_version,
        rule_set_version=rule_set_version,
        rules=sorted_rules,
    )
