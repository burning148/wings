"""系统探针与元数据接口的 Pydantic v2 HTTP 响应契约。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict


class HealthzResponse(BaseModel):
    """纯存活探针响应（不检查数据库或外部依赖）。"""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"]
    service: str
    app_env: str
    version: str


class ReadinessCheckResult(BaseModel):
    """单个就绪子系统的检查结果。"""

    model_config = ConfigDict(extra="forbid")

    ok: bool
    detail: str


class ReadyzResponse(BaseModel):
    """跨数据库、迁移状态与静态配置汇总的就绪探针载荷。"""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ready", "not_ready"]
    checks: dict[str, ReadinessCheckResult]


class SystemInfoResponse(BaseModel):
    """已鉴权的系统运行时信息摘要。"""

    model_config = ConfigDict(extra="forbid")

    service: str
    version: str
    app_env: str
    auth_required: bool
    sandbox_reset_enabled: bool
    modules: list[str]
