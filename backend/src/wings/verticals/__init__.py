"""Vertical business domain packages (`WorkItem` plugins) for Wings (ADR-0008).

Each subpackage under `wings.verticals` owns one business domain and must never
import another sibling vertical package or `wings.api`.
"""
