"""共享工作流依赖容器与 Git SHA 解析器（ADR-0008 / ADR-0009）。"""

from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from wings.delivery_and_audit import DeliveryAuditRepository, TelemetryExporter
from wings.model_gateway import ModelGateway
from wings.platform.agent_runtime.policy_gate import ToolPolicyGate
from wings.platform.agent_runtime.prompts import PromptRegistry
from wings.platform.agent_runtime.tool_registry import ToolRegistry


def resolve_git_sha() -> str:
    """从环境变量或 git 元数据解析当前提交 SHA，且不阻断启动流程。"""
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
    """在所有处置事项（WorkItem）与 Copilot Agent 流程间共享的注入式运行时依赖。"""

    session_factory: async_sessionmaker[AsyncSession]
    database_url: str
    model_gateway: ModelGateway
    telemetry_exporter: TelemetryExporter
    prompt_registry: PromptRegistry
    git_sha: str = "dev-local"
    audit_repo: DeliveryAuditRepository = field(default_factory=DeliveryAuditRepository)
    tool_registry: ToolRegistry | None = None
    policy_gate: ToolPolicyGate | None = None
    # 进程级共享 LangGraph Checkpointer（由 lifespan 注入，避免按次临时建连）
    checkpointer: Any | None = None
