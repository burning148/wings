"""Shared workflow dependency container and Git SHA resolver (ADR-0008 / ADR-0009)."""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit import DeliveryAuditRepository, TelemetryExporter
from wings.model_gateway import ModelGateway
from wings.platform.agent_runtime.policy_gate import ToolPolicyGate
from wings.platform.agent_runtime.prompts import PromptRegistry
from wings.platform.agent_runtime.tool_registry import ToolRegistry


def resolve_git_sha() -> str:
    """Resolve current commit SHA from env or git metadata without failing startup."""
    env_sha = os.environ.get("WINGS_GIT_SHA") or os.environ.get("GIT_SHA")
    if env_sha and env_sha.strip():
        return env_sha.strip()[:40]
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            stderr=subprocess.DEVNULL,
            timeout=2,
        )
        sha = out.decode("utf-8").strip()
        if sha:
            return sha
    except Exception:
        pass
    return "dev-local"


@dataclass(frozen=True)
class WorkflowDependencies:
    """Injected runtime dependencies shared across all WorkItem and Copilot Agent flows."""

    session_factory: async_sessionmaker[AsyncSession]
    database_url: str
    model_gateway: ModelGateway
    telemetry_exporter: TelemetryExporter
    prompt_registry: PromptRegistry
    git_sha: str = "dev-local"
    audit_repo: DeliveryAuditRepository = field(default_factory=DeliveryAuditRepository)
    tool_registry: ToolRegistry | None = None
    policy_gate: ToolPolicyGate | None = None
