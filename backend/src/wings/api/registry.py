"""Composition root registries for WorkItemPlugins and unified ToolSpecs (ADR-0008 / ADR-0009)."""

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
    """Create a WorkItemRegistry populated with all active vertical WorkItem plugins."""
    registry = WorkItemRegistry()
    registry.register(TicketWorkItemPlugin())
    registry.register(ComplianceReviewWorkItemPlugin())
    return registry


def build_default_tool_registry() -> ToolRegistry:
    """Create a ToolRegistry populated with compliance, ledger, and copilot tools."""
    registry = ToolRegistry()
    register_compliance_knowledge_tools(registry)
    register_domain_ledger_tools(registry)
    register_staff_copilot_write_tools(registry)
    return registry


def build_default_policy_gate(tool_registry: ToolRegistry | None = None) -> ToolPolicyGate:
    """Create a ToolPolicyGate bound to the default or provided ToolRegistry."""
    return ToolPolicyGate(tool_registry or build_default_tool_registry())


@lru_cache(maxsize=1)
def get_default_work_item_registry() -> WorkItemRegistry:
    """Return the singleton default WorkItemRegistry for the API process."""
    return build_default_work_item_registry()


@lru_cache(maxsize=1)
def get_default_tool_registry() -> ToolRegistry:
    """Return the singleton default ToolRegistry for the API process."""
    return build_default_tool_registry()
