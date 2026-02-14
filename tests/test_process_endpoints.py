from pathlib import Path
import time

from fastapi.testclient import TestClient
import fitz
import pytest

from app.api import tasks as tasks_api
from app.main import app
from app.services.model_client import ModelCallResult


REQUEST_HEADERS = {"X-Api-Key": "test-model-key"}


@pytest.fixture(autouse=True)
def mock_model_client(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fake_invoke_document(**_kwargs) -> ModelCallResult:
        return ModelCallResult(
            model="demo-free-model",
            content='{"order_no":"A-1","buyer_name":"Bob","seller_name":"ACME"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage={"prompt_tokens": 11, "completion_tokens": 5},
        )

    monkeypatch.setattr(tasks_api.model_client, "invoke_document", _fake_invoke_document)
    monkeypatch.setattr(
        tasks_api.model_client,
        "list_models",
        lambda **_kwargs: [{"id": "demo-pro:free"}, {"id": "demo-pro"}],
    )
    monkeypatch.setattr(tasks_api.model_client, "select_free_model_with_preference", lambda **_kwargs: "demo-pro:free")


def test_process_sync_returns_success() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/process",
            files={"file": ("demo.jpg", b"fake-image-content", "image/jpeg")},
            data={"sync": "true", "config_name": "page1"},
            headers=REQUEST_HEADERS,
        )

    assert response.status_code == 200
    assert response.headers["x-trace-id"]
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["task_id"]
    assert payload["result"]["file_name"] == "demo.jpg"
    assert payload["result"]["config_name"] == "page1"
    assert payload["result"]["model"] == "demo-free-model"
    assert payload["result"]["output"]["order_no"] == "A-1"
    assert payload["result"]["message"] == "Document processed by upstream model"
    temp_path = Path(payload["result"]["temp_file_used"])
    assert not temp_path.exists()
    assert isinstance(payload["cost_ms"], int)
    assert "usage" not in payload
    assert "subtask_details" not in payload
    assert "raw_output" not in payload


def test_process_sync_debug_true_returns_verbose_response() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/process",
            files={"file": ("demo.jpg", b"fake-image-content", "image/jpeg")},
            data={"sync": "true", "debug": "true", "config_name": "page1"},
            headers=REQUEST_HEADERS,
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "success"
    assert payload["task_id"]
    assert payload["usage"]["prompt_tokens"] == 11
    assert payload["subtask_details"][0]["status"] == "success"
    assert isinstance(payload["raw_output"], str)
    assert isinstance(payload["cost_ms"], int)


def test_process_async_and_query_task() -> None:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "invoice page")
    pdf_bytes = doc.tobytes()
    doc.close()

    with TestClient(app) as client:
        submit_resp = client.post(
            "/api/v1/process",
            files={"file": ("demo.pdf", pdf_bytes, "application/pdf")},
            data={"sync": "false", "config_name": "page1"},
            headers=REQUEST_HEADERS,
        )
        assert submit_resp.status_code == 200

        submit_payload = submit_resp.json()
        assert submit_payload["status"] == "processing"
        task_id = submit_payload["task_id"]

        latest_status = None
        for _ in range(5):
            query_resp = client.get(f"/api/v1/tasks/{task_id}")
            assert query_resp.status_code == 200
            query_payload = query_resp.json()
            latest_status = query_payload["status"]
            if latest_status == "success":
                assert query_payload["config_name"] == "page1"
                assert query_payload["result"]["file_name"] == "demo.pdf"
                assert query_payload["result"]["model"] == "demo-free-model"
                assert query_payload["result"]["output"]["order_no"] == "A-1"
                assert "raw_output" not in query_payload
                assert "usage" not in query_payload
                assert "subtask_details" not in query_payload
                verbose_resp = client.get(f"/api/v1/tasks/{task_id}?debug=true")
                assert verbose_resp.status_code == 200
                verbose_payload = verbose_resp.json()
                assert isinstance(verbose_payload.get("raw_output"), str)
                assert verbose_payload.get("usage", {}).get("prompt_tokens") == 11
                assert len(verbose_payload.get("subtask_details") or []) >= 1
                assert verbose_payload["subtask_details"][0]["stage"] == "extract"
                temp_path = Path(query_payload["result"]["temp_file_used"])
                assert not temp_path.exists()
                return
            time.sleep(0.05)

        assert latest_status in {"processing", "success"}


def test_process_pdf_route_mode_records_subtasks() -> None:
    doc = fitz.open()
    page1 = doc.new_page()
    page1.insert_text((72, 72), "invoice page 1")
    page2 = doc.new_page()
    page2.insert_text((72, 72), "invoice page 2")
    page3 = doc.new_page()
    page3.insert_text((72, 72), "invoice page 3")
    pdf_bytes = doc.tobytes()
    doc.close()

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/process",
            files={"file": ("route.pdf", pdf_bytes, "application/pdf")},
            data={"sync": "true", "config_name": "Invoice_Route_Demo", "debug": "true"},
            headers=REQUEST_HEADERS,
        )

    assert response.status_code == 200
    payload = response.json()
    assert payload["result"]["config_name"] == "Invoice_Route_Demo"
    assert payload["result"]["route_plan_size"] >= 2
    route_output = payload["result"]["route_output"]
    assert isinstance(route_output, dict)
    assert len(route_output) >= 2
    for value in route_output.values():
        assert isinstance(value, dict)
        assert value["order_no"] == "A-1"
    assert len(payload["subtask_details"]) >= 2
    stages = [detail.get("stage") for detail in payload["subtask_details"]]
    assert stages.count("extract") >= 2
    if "final_structure" in stages:
        final_detail = next(detail for detail in payload["subtask_details"] if detail.get("stage") == "final_structure")
        assert final_detail["status"] == "success"


def test_process_rejects_invalid_file_type() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/process",
            files={"file": ("notes.txt", b"hello", "text/plain")},
            data={"sync": "true"},
            headers=REQUEST_HEADERS,
        )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["error_code"] == "INVALID_FILE_TYPE"


def test_query_not_found_task() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/tasks/not-exists")

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["error_code"] == "TASK_NOT_FOUND"


def test_process_rejects_unknown_config() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/process",
            files={"file": ("demo.jpg", b"fake-image-content", "image/jpeg")},
            data={"sync": "true", "config_name": "not_exists"},
            headers=REQUEST_HEADERS,
        )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["error_code"] == "CONFIG_NOT_FOUND"


def test_process_requires_x_api_key_header() -> None:
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/process",
            files={"file": ("demo.jpg", b"fake-image-content", "image/jpeg")},
            data={"sync": "true"},
        )

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["error_code"] == "MISSING_MODEL_API_KEY"


def test_models_requires_x_api_key_header() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/models")

    assert response.status_code == 400
    detail = response.json()["detail"]
    assert detail["error_code"] == "MISSING_MODEL_API_KEY"


def test_list_upstream_models_endpoint() -> None:
    with TestClient(app) as client:
        response = client.get("/api/v1/models?prefer_multimodal=true", headers=REQUEST_HEADERS)

    assert response.status_code == 200
    payload = response.json()
    assert payload["selected_free_model"] == "demo-pro:free"
    assert "demo-pro:free" in payload["models"]


def test_metrics_record_task_success() -> None:
    with TestClient(app) as client:
        submit = client.post(
            "/api/v1/process",
            files={"file": ("metrics.jpg", b"fake-image-content", "image/jpeg")},
            data={"sync": "true", "config_name": "page1"},
            headers=REQUEST_HEADERS,
        )
        assert submit.status_code == 200
        metrics_response = client.get("/metrics")

    assert metrics_response.status_code == 200
    assert 'llm_call_task_total{status="success"}' in metrics_response.text
    assert "llm_call_task_cost_ms_bucket" in metrics_response.text
