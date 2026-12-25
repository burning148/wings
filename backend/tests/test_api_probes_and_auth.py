"""wings.api 应用工厂行为测试：探针、DEMO_ACCESS_TOKEN 鉴权门禁与静态资源托管。"""

from __future__ import annotations

from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from wings.api.app import create_app
from wings.api.config import AppSettings
from wings.api.probes import ReadinessCheckResult, ReadinessReport
from wings.shared import ConfigurationError


class _StubReadinessProbe:
    def __init__(self, *, ready: bool, detail: str = "ok", explode: bool = False) -> None:
        self._ready = ready
        self._detail = detail
        self._explode = explode
        self.calls = 0

    async def check(self) -> ReadinessReport:
        self.calls += 1
        if self._explode:
            raise RuntimeError("DB unreachable")
        return ReadinessReport(
            ready=self._ready,
            checks={
                "database": ReadinessCheckResult(ok=self._ready, detail=self._detail),
                "config": ReadinessCheckResult(ok=True, detail="loaded"),
            },
        )


async def test_healthz_is_pure_liveness_without_touching_readiness_probe() -> None:
    probe = _StubReadinessProbe(ready=False, explode=True)
    app = create_app(AppSettings(app_env="local"), readiness_probe=probe)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/healthz")

    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["service"] == "wings"
    assert body["app_env"] == "local"
    assert probe.calls == 0


async def test_readyz_reflects_probe_status_200_and_503() -> None:
    healthy_probe = _StubReadinessProbe(ready=True, detail="alembic head verified")
    healthy_app = create_app(AppSettings(app_env="local"), readiness_probe=healthy_probe)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=healthy_app), base_url="http://testserver"
    ) as client:
        ok_resp = await client.get("/readyz")

    assert ok_resp.status_code == 200
    assert ok_resp.json()["status"] == "ready"
    assert ok_resp.json()["checks"]["database"]["ok"] is True

    degraded_probe = _StubReadinessProbe(ready=False, detail="pending migration")
    degraded_app = create_app(AppSettings(app_env="local"), readiness_probe=degraded_probe)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=degraded_app), base_url="http://testserver"
    ) as client:
        fail_resp = await client.get("/readyz")

    assert fail_resp.status_code == 503
    assert fail_resp.json()["status"] == "not_ready"
    assert fail_resp.json()["checks"]["database"]["ok"] is False


def test_non_local_env_requires_demo_access_token_fail_fast() -> None:
    for env in ("demo", "staging", "production"):
        with pytest.raises(ConfigurationError):
            create_app(AppSettings(app_env=env, demo_access_token=None))


def test_staging_and_production_require_non_default_session_secret() -> None:
    for env in ("staging", "production"):
        with pytest.raises(ConfigurationError) as exc_info:
            create_app(
                AppSettings(
                    app_env=env,
                    demo_access_token=SecretStr("secret-token-123"),
                    use_fake_provider=True,
                    frontend_dist_dir=None,
                )
            )
        assert "SESSION_SECRET" in exc_info.value.message

        app = create_app(
            AppSettings(
                app_env=env,
                demo_access_token=SecretStr("secret-token-123"),
                session_secret=SecretStr("prod-hmac-secret-override-999"),
                use_fake_provider=True,
                frontend_dist_dir=None,
            ),
            readiness_probe=_StubReadinessProbe(ready=True),
        )
        assert app is not None


async def test_demo_access_token_gate_protects_api_but_exempts_probes() -> None:
    probe = _StubReadinessProbe(ready=True)
    settings = AppSettings(
        app_env="demo",
        demo_access_token=SecretStr("secret-demo-token-123"),
    )
    app = create_app(settings, readiness_probe=probe)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        # 探针接口始终跳过令牌鉴权
        assert (await client.get("/healthz")).status_code == 200
        assert (await client.get("/readyz")).status_code == 200

        # API 接口需要有效令牌
        assert (await client.get("/api/v1/system/info")).status_code == 401
        assert (
            await client.get(
                "/api/v1/system/info",
                headers={"Authorization": "Bearer wrong-token"},
            )
        ).status_code == 401

        # 有效的 Bearer 令牌请求成功
        bearer_resp = await client.get(
            "/api/v1/system/info",
            headers={"Authorization": "Bearer secret-demo-token-123"},
        )
        assert bearer_resp.status_code == 200
        assert bearer_resp.json()["auth_required"] is True

        # 有效的 X-Demo-Access-Token 请求头同样成功
        header_resp = await client.get(
            "/api/v1/system/info",
            headers={"X-Demo-Access-Token": "secret-demo-token-123"},
        )
        assert header_resp.status_code == 200

    # 通过原始 ASGI 字节头直传非 ASCII Demo Token，确认服务端返回 401 而非 TypeError 500
    status_code = 0

    async def _receive() -> dict[str, object]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(message: MutableMapping[str, Any]) -> None:
        nonlocal status_code
        if message["type"] == "http.response.start":
            status_code = int(message["status"])  # type: ignore[arg-type]

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": "/api/v1/system/info",
        "raw_path": b"/api/v1/system/info",
        "query_string": b"",
        "headers": [(b"host", b"testserver"), (b"x-demo-access-token", b"bad-\xe9-token")],
    }
    await app(scope, _receive, _send)
    assert status_code == 401


async def test_local_env_allows_no_auth_on_api() -> None:
    probe = _StubReadinessProbe(ready=True)
    app = create_app(AppSettings(app_env="local", demo_access_token=None), readiness_probe=probe)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        resp = await client.get("/api/v1/system/info")

    assert resp.status_code == 200
    assert resp.json()["auth_required"] is False


async def test_static_vite_dist_hosting_and_spa_fallback(tmp_path: Path) -> None:
    dist_dir = tmp_path / "dist"
    assets_dir = dist_dir / "assets"
    assets_dir.mkdir(parents=True)
    (dist_dir / "index.html").write_text(
        "<!doctype html><html><body><div id='root'>Wings UI</div></body></html>",
        encoding="utf-8",
    )
    (assets_dir / "bundle.js").write_text("console.log('wings');", encoding="utf-8")

    probe = _StubReadinessProbe(ready=True)
    settings = AppSettings(app_env="local", frontend_dist_dir=dist_dir)
    app = create_app(settings, readiness_probe=probe)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://testserver"
    ) as client:
        root_resp = await client.get("/")
        assert root_resp.status_code == 200
        assert "Wings UI" in root_resp.text

        asset_resp = await client.get("/assets/bundle.js")
        assert asset_resp.status_code == 200
        assert "console.log('wings')" in asset_resp.text

        spa_resp = await client.get("/workbench/approvals/APR-1001")
        assert spa_resp.status_code == 200
        assert "Wings UI" in spa_resp.text

        missing_api_resp = await client.get("/api/v1/does-not-exist")
        assert missing_api_resp.status_code == 404
        assert "Wings UI" not in missing_api_resp.text


def test_create_app_fail_fast_on_missing_active_provider_keys_and_missing_pricing(
    tmp_path: Path,
) -> None:
    # 真实模式缺少活跃模型供应商 API Key -> 快速失败并抛出 ConfigurationError
    with pytest.raises(ConfigurationError) as key_exc:
        create_app(
            AppSettings(
                app_env="local",
                ark_api_key=None,
                gemini_api_key=None,
                use_fake_provider=False,
                allow_single_provider_degraded=False,
                frontend_dist_dir=None,
            )
        )
    assert "doubao_ark" in key_exc.value.message or "google_gemini" in key_exc.value.message

    # pricing_catalog.yaml 缺少模型定价 -> 即使启用 Fake 模式也快速失败
    (tmp_path / "model_routing.yaml").write_text(
        """
routing_version: "2026-04-broken"
tiers:
  fast:
    primary:
      provider: "doubao_ark"
      model_id: "unpriced-fast"
  standard:
    primary:
      provider: "doubao_ark"
      model_id: "unpriced-standard"
  reasoning:
    primary:
      provider: "doubao_ark"
      model_id: "unpriced-reasoning"
""".strip()
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "pricing_catalog.yaml").write_text(
        'pricing_version: "empty"\nusd_to_cny_rate: 7.25\nmodels: {}\n',
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError) as price_exc:
        create_app(
            AppSettings(
                app_env="local",
                config_dir=tmp_path,
                ark_model_override=None,
                use_fake_provider=True,
                frontend_dist_dir=None,
            )
        )
    assert "unpriced-fast" in price_exc.value.message


async def test_readyz_validates_model_gateway_readiness_without_live_calls_or_secret_leaks() -> (
    None
):
    from wings.api.probes import validate_model_gateway_readiness

    ark_secret = "ark-secret-readyz-check-123"
    gemini_secret = "gemini-secret-readyz-check-456"

    ok_settings = AppSettings(
        app_env="local",
        ark_api_key=SecretStr(ark_secret),
        gemini_api_key=SecretStr(gemini_secret),
        frontend_dist_dir=None,
    )
    ok_result = validate_model_gateway_readiness(ok_settings.to_model_gateway_settings())
    assert ok_result.ok is True
    assert ark_secret not in ok_result.detail
    assert gemini_secret not in ok_result.detail

    degraded_settings = AppSettings(
        app_env="local",
        ark_api_key=SecretStr(ark_secret),
        gemini_api_key=None,
        allow_single_provider_degraded=True,
        frontend_dist_dir=None,
    )
    degraded_result = validate_model_gateway_readiness(
        degraded_settings.to_model_gateway_settings()
    )
    assert degraded_result.ok is True
    assert "degraded=true" in degraded_result.detail
    assert ark_secret not in degraded_result.detail

    missing_settings = AppSettings(
        app_env="local",
        ark_api_key=None,
        gemini_api_key=None,
        allow_single_provider_degraded=False,
        frontend_dist_dir=None,
    )
    missing_result = validate_model_gateway_readiness(missing_settings.to_model_gateway_settings())
    assert missing_result.ok is False
    assert "doubao_ark" in missing_result.detail


async def test_legacy_workbench_and_ops_routes_are_permanently_removed() -> None:
    probe = _StubReadinessProbe(ready=True)

    for app in (
        create_app(
            AppSettings(
                app_env="local",
                use_fake_provider=True,
                frontend_dist_dir=None,
            ),
            readiness_probe=probe,
        ),
        create_app(
            AppSettings(
                app_env="production",
                demo_access_token=SecretStr("prod-token-123"),
                session_secret=SecretStr("prod-session-secret-override-999"),
                use_fake_provider=True,
                frontend_dist_dir=None,
            ),
            readiness_probe=probe,
        ),
    ):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://testserver"
        ) as client:
            for removed_path in (
                "/api/v1/cases",
                "/api/v1/approvals",
                "/api/v1/prompts",
                "/api/v1/compliance-rules",
            ):
                assert (await client.get(removed_path)).status_code == 404
            # 生产环境工作空间认证与工作会话（WorkThread）路由保持挂载
            assert (await client.get("/api/v1/auth/me")).status_code == 401
            assert (await client.get("/api/v1/workspace/threads")).status_code == 401
