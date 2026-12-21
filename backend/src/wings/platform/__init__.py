"""Wings 业务无关平台内核（ADR-0008 / ADR-0009）。

严禁引入 HTTP 框架（`fastapi` / `starlette`），也不得依赖
`wings.domain_ledger`、`wings.verticals` 或 `wings.api`。
"""
