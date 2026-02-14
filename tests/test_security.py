from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.services.model_client import ModelClient, ModelClientError


def test_api_key_auth_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_API_KEY_ENABLED", "true")
    monkeypatch.setenv("APP_API_KEY_VALUE", "secret-key")
    monkeypatch.setenv("APP_API_RATE_LIMIT_PER_MINUTE", "0")

    with TestClient(app) as client:
        unauthorized = client.get("/api/v1/tasks/not-exists")
        assert unauthorized.status_code == 401
        assert unauthorized.json()["detail"]["error_code"] == "UNAUTHORIZED"

        authorized = client.get("/api/v1/tasks/not-exists", headers={"x-api-key": "secret-key"})
        assert authorized.status_code == 404
        assert authorized.json()["detail"]["error_code"] == "TASK_NOT_FOUND"


def test_api_rate_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_API_KEY_ENABLED", "false")
    monkeypatch.delenv("APP_API_KEY_VALUE", raising=False)
    monkeypatch.setenv("APP_API_RATE_LIMIT_PER_MINUTE", "1")

    with TestClient(app) as client:
        first = client.get("/api/v1/tasks/not-exists")
        second = client.get("/api/v1/tasks/not-exists")

    assert first.status_code == 404
    assert second.status_code == 429
    assert second.json()["detail"]["error_code"] == "RATE_LIMITED"


def test_model_domain_whitelist_blocks_unknown_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MODEL_DOMAIN_WHITELIST", "example.com")
    monkeypatch.setenv("APP_MODEL_BASE_URL", "http://localhost:3000")
    client = ModelClient()

    with pytest.raises(ModelClientError, match="Blocked model base URL host"):
        client._assert_base_url_allowed("http://localhost:3000")


def test_model_domain_whitelist_allows_configured_host(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MODEL_DOMAIN_WHITELIST", "localhost")
    monkeypatch.setenv("APP_MODEL_BASE_URL", "http://localhost:3000")
    client = ModelClient()

    client._assert_base_url_allowed("http://localhost:3000")
