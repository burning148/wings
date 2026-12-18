"""Business-agnostic platform kernel for Wings (ADR-0008 / ADR-0009).

Must remain free of HTTP framework imports (`fastapi` / `starlette`) and must not
depend on `wings.domain_ledger`, `wings.verticals`, or `wings.api`.
"""
