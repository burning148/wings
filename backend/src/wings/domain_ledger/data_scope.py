"""通用 SQL 级三级数据域范围（DataScope）过滤条件构建器（ADR-0017）。

供 `domain_ledger`、`verticals` 及 Phase 2 并行子核查 / 受控写工具零返工复用。
严禁依赖 Prompt 约束防越权，所有数据域隔离必须通过 SQLAlchemy WHERE 子句在数据库层执行。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import ColumnElement, false, or_

from wings.shared import DataScope


def build_data_scope_clause(
    data_scope: DataScope | None,
    *,
    client_col: Any,
    site_col: Any | None = None,
) -> ColumnElement[bool] | None:
    """将三级 DataScope 编译为 SQLAlchemy WHERE 条件表达式。

    语义：
    - `data_scope is None` 或 `data_scope.is_all`：返回 `None`（不施加额外 SQL 过滤）。
    - `data_scope.is_empty`：返回 `false()`（Fail-Closed，零行返回）。
    - 存在 `client_ids`：匹配 `client_col IN (...)`，自动覆盖该企业下既有及未来新增的所有 `Site`。
    - 存在 `site_ids` 且传入 `site_col`：匹配 `site_col IN (...)`。
    - 两者取并集（`OR`）。
    """
    if data_scope is None or data_scope.is_all:
        return None
    if data_scope.is_empty:
        return false()

    conditions: list[ColumnElement[bool]] = []
    if data_scope.client_ids:
        conditions.append(client_col.in_(sorted(data_scope.client_ids)))
    if data_scope.site_ids and site_col is not None:
        conditions.append(site_col.in_(sorted(data_scope.site_ids)))

    if not conditions:
        return false()
    if len(conditions) == 1:
        return conditions[0]
    return or_(*conditions)
