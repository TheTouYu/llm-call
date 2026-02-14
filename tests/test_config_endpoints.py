from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from app.api import tasks as tasks_api
from app.main import app
from app.services.config_manager import ConfigManager


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


@pytest.fixture
def temp_config_manager(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ConfigManager:
    config_file = tmp_path / "defaults.json"
    _write(
        config_file,
        """
{
  "demo": {
    "_args": {"model": "m1"}
  }
}
""".strip(),
    )
    manager = ConfigManager(tmp_path)
    manager.load_all()
    monkeypatch.setattr(tasks_api, "config_manager", manager)
    return manager


def test_config_crud_endpoints(temp_config_manager: ConfigManager) -> None:
    with TestClient(app) as client:
        listed = client.get("/api/v1/configs")
        assert listed.status_code == 200
        assert "demo" in listed.json()["configs"]

        upserted = client.put(
            "/api/v1/configs/new_invoice",
            json={
                "_args": {
                    "model": "m2",
                    "temperature": 0.2,
                },
                "response_format": {"invoice_no": "string"},
            },
        )
        assert upserted.status_code == 200
        assert upserted.json()["name"] == "new_invoice"

        detail = client.get("/api/v1/configs/new_invoice")
        assert detail.status_code == 200
        assert detail.json()["config"]["_args"]["model"] == "m2"

        deleted = client.delete("/api/v1/configs/new_invoice")
        assert deleted.status_code == 200
        assert deleted.json()["name"] == "new_invoice"

        missing = client.get("/api/v1/configs/new_invoice")
        assert missing.status_code == 404
        assert missing.json()["detail"]["error_code"] == "CONFIG_NOT_FOUND"


def test_upsert_invalid_config_returns_400(temp_config_manager: ConfigManager) -> None:
    with TestClient(app) as client:
        response = client.put("/api/v1/configs/bad", json={"response_format": {"a": "string"}})

    assert response.status_code == 400
    assert response.json()["detail"]["error_code"] == "INVALID_CONFIG"


def test_delete_referenced_config_returns_400(temp_config_manager: ConfigManager) -> None:
    temp_config_manager.upsert(
        "router",
        {
            "_args": {
                "model": "m2",
                "use_pdf_mode": "route",
                "route_rules": [{"pages": [0], "config": "demo"}],
            },
        },
    )

    with TestClient(app) as client:
        response = client.delete("/api/v1/configs/demo")

    assert response.status_code == 400
    assert response.json()["detail"]["error_code"] == "INVALID_CONFIG"


def test_config_write_requires_admin_key_when_enabled(
    temp_config_manager: ConfigManager,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("APP_CONFIG_ADMIN_KEY", "cfg-admin-1")

    with TestClient(app) as client:
        denied_put = client.put(
            "/api/v1/configs/secure_one",
            json={"_args": {"model": "m1"}},
        )
        assert denied_put.status_code == 403
        assert denied_put.json()["detail"]["error_code"] == "CONFIG_ADMIN_FORBIDDEN"

        allowed_put = client.put(
            "/api/v1/configs/secure_one",
            headers={"x-config-admin-key": "cfg-admin-1"},
            json={"_args": {"model": "m1"}},
        )
        assert allowed_put.status_code == 200

        denied_delete = client.delete("/api/v1/configs/secure_one")
        assert denied_delete.status_code == 403
        assert denied_delete.json()["detail"]["error_code"] == "CONFIG_ADMIN_FORBIDDEN"

        allowed_delete = client.delete(
            "/api/v1/configs/secure_one",
            headers={"x-config-admin-key": "cfg-admin-1"},
        )
        assert allowed_delete.status_code == 200
