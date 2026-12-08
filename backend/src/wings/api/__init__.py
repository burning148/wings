"""Composition root: FastAPI application factory, probes, auth gate, and static hosting."""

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
