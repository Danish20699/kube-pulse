import httpx
import pytest
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from app.main import create_app


class FakeRedis:
    def __init__(self, should_fail: bool = False) -> None:
        self.should_fail = should_fail

    async def ping(self) -> bool:
        if self.should_fail:
            raise RedisConnectionError("connection refused")
        return True

    async def aclose(self) -> None:
        return None


def test_root_returns_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_VERSION", "v2")
    with TestClient(create_app()) as client:
        response = client.get("/")
    assert response.status_code == 200
    body = response.json()
    assert body["service"] == "kube-pulse"
    assert body["version"] == "v2"
    assert body["instance"]


def test_healthz_stays_alive_even_when_redis_is_down() -> None:
    with TestClient(create_app()) as client:
        client.app.state.redis = FakeRedis(should_fail=True)
        response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_readyz_without_redis(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REDIS_URL", raising=False)
    with TestClient(create_app()) as client:
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "redis": "not_configured"}


def test_readyz_returns_503_when_redis_unavailable() -> None:
    with TestClient(create_app()) as client:
        client.app.state.redis = FakeRedis(should_fail=True)
        response = client.get("/readyz")
    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "redis": "unavailable"}
    assert "connection refused" not in response.text


def test_readyz_returns_200_when_redis_connected() -> None:
    with TestClient(create_app()) as client:
        client.app.state.redis = FakeRedis(should_fail=False)
        response = client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "redis": "connected"}


def test_add_target_rejects_invalid_scheme() -> None:
    with TestClient(create_app()) as client:
        response = client.post(
            "/targets",
            json={"name": "bad", "url": "ftp://example.com/file"},
        )
    assert response.status_code == 422


def test_add_target_and_run_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    real_async_client = httpx.AsyncClient
    transport = httpx.MockTransport(
        lambda request: httpx.Response(200, json={"ok": True})
    )

    def fake_client(*args: object, **kwargs: object) -> httpx.AsyncClient:
        return real_async_client(transport=transport, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", fake_client)

    with TestClient(create_app()) as client:
        create_resp = client.post(
            "/targets",
            json={"name": "demo", "url": "https://example.com/health"},
        )
        assert create_resp.status_code == 201

        checks_resp = client.get("/checks")
        assert checks_resp.status_code == 200
        body = checks_resp.json()
        assert body["count"] == 1
        assert body["results"][0]["ok"] is True
        assert body["results"][0]["status_code"] == 200
        assert body["results"][0]["error"] is None


def test_metrics_endpoint_exposed() -> None:
    with TestClient(create_app()) as client:
        client.get("/")
        response = client.get("/metrics")
    assert response.status_code == 200
    assert "http_requests_total" in response.text


def test_dashboard_serves_html() -> None:
    with TestClient(create_app()) as client:
        response = client.get("/dashboard")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "kube-pulse" in response.text
