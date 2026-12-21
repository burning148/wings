"""组合根中用于 WorkItemPlugin 与统一 ToolSpec 的注册表（ADR-0008 / ADR-0009）。"""

from __future__ import annotations

from functools import lru_cache

from wings.domain_ledger import register_domain_ledger_tools
from wings.platform.agent_runtime import (
    ToolPolicyGate,
    ToolRegistry,
    register_compliance_knowledge_tools,
)
from wings.platform.hitl import WorkItemRegistry
from wings.verticals.compliance_reviews import ComplianceReviewWorkItemPlugin
from wings.verticals.staff_copilot import register_staff_copilot_write_tools
from wings.verticals.tickets import TicketWorkItemPlugin


def build_default_work_item_registry() -> WorkItemRegistry:
    """创建包含所有已启用垂直业务线处置事项（WorkItem）插件的注册表。"""
    registry = WorkItemRegistry()
    registry.register(TicketWorkItemPlugin())
    registry.register(ComplianceReviewWorkItemPlugin())
    return registry


def build_default_tool_registry() -> ToolRegistry:
    """创建包含合规规则、账本查询与 Copilot 工具的统一工具注册表。"""
    registry = ToolRegistry()
    register_compliance_knowledge_tools(registry)
    register_domain_ledger_tools(registry)
    register_staff_copilot_write_tools(registry)
    return registry


def build_default_policy_gate(tool_registry: ToolRegistry | None = None) -> ToolPolicyGate:
    """创建绑定到默认或指定 ToolRegistry 的 ToolPolicyGate 策略门控。"""
    return ToolPolicyGate(tool_registry or build_default_tool_registry())


@lru_cache(maxsize=1)
def get_default_work_item_registry() -> WorkItemRegistry:
    """返回 API 进程级单例默认 WorkItemRegistry。"""
    return build_default_work_item_registry()


@lru_cache(maxsize=1)
def get_default_tool_registry() -> ToolRegistry:
    """返回 API 进程级单例默认 ToolRegistry。"""
    return build_default_tool_registry()
