"""组合根：FastAPI 应用工厂、就绪探针、鉴权门禁与静态资源托管。"""

from wings.api.app import create_app
from wings.api.config import AppSettings
from wings.api.probes import DatabaseReadinessProbe, ReadinessProbe, ReadinessReport

__all__ = [
    "AppSettings",
    "DatabaseReadinessProbe",
    "ReadinessProbe",
    "ReadinessReport",
    "create_app",
]
