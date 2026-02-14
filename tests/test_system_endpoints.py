from fastapi.testclient import TestClient

from app.main import app


def test_health_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/health")

    assert response.status_code == 200
    assert response.headers["x-trace-id"]
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "llm-call"
    assert payload["version"] == "0.1.0"
    assert payload["timestamp"]


def test_info_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/info")

    assert response.status_code == 200
    assert response.headers["x-trace-id"]
    payload = response.json()
    assert payload["service"] == "llm-call"
    assert payload["version"] == "0.1.0"
    assert payload["environment"] == "dev"
    assert payload["api_version"] == "v1"
    assert "/api/v1/process" in payload["supported_endpoints"]
    assert "/api/v1/models" in payload["supported_endpoints"]
    assert "/metrics" in payload["supported_endpoints"]
    assert "page1" in payload["loaded_configs"]
    assert payload["config_last_error"] is None
    assert payload["timestamp"]


def test_metrics_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/metrics")

    assert response.status_code == 200
    assert response.headers["x-trace-id"]
    assert "text/plain" in response.headers["content-type"]
    assert "# HELP llm_call_task_total" in response.text
    assert "# HELP llm_call_task_cost_ms" in response.text
    assert "# HELP llm_call_pdf_pages_total" in response.text
