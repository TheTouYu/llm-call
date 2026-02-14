import pytest

from app.services.config_manager import ModelConfig
from app.services.model_client import ModelClient


def test_invoke_document_can_skip_response_format_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MODEL_PREFER_FREE", "false")
    client = ModelClient()

    captured: dict[str, object] = {}

    def _fake_request_json(method: str, path: str, api_key: str, body: dict | None) -> dict:
        captured["method"] = method
        captured["path"] = path
        captured["body"] = body
        return {
            "choices": [
                {"message": {"content": '{"ok":true}'}}
            ]
        }

    monkeypatch.setattr(client, "_request_json", _fake_request_json)
    config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "deepseek/deepseek-ocr-2",
                "apikey": "sk-test",
                "use_prompt_content": True,
                "prompt": "请识别文本",
            },
            "response_format": {"order_no": None},
        },
    )

    client.invoke_document(
        config_name="General_Order",
        config=config,
        file_name="demo.png",
        temp_file_path="tmp/demo.png",
        payload_size=123,
        image_payloads=[b"\x89PNG\r\n\x1a\n"],
        enforce_response_format_prompt=False,
    )

    body = captured["body"]
    assert isinstance(body, dict)
    messages = body["messages"]
    user_content = messages[1]["content"]
    assert isinstance(user_content, list)
    assert "Response format constraints" not in user_content[0]["text"]


def test_invoke_document_injects_dynamic_response_format_constraints(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_MODEL_PREFER_FREE", "false")
    client = ModelClient()

    captured: dict[str, object] = {}

    def _fake_request_json(method: str, path: str, api_key: str, body: dict | None) -> dict:
        captured["body"] = body
        return {"choices": [{"message": {"content": '{"ok":true}'}}]}

    monkeypatch.setattr(client, "_request_json", _fake_request_json)
    config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "deepseek/deepseek-ocr-2",
                "apikey": "sk-test",
                "use_prompt_content": True,
                "prompt": "请识别文本",
            },
            "response_format": {"字段A": None, "字段B": None},
        },
    )

    client.invoke_document(
        config_name="dynamic_schema_case",
        config=config,
        file_name="demo.png",
        temp_file_path="tmp/demo.png",
        payload_size=123,
        image_payloads=[b"\x89PNG\r\n\x1a\n"],
        enforce_response_format_prompt=True,
    )

    body = captured["body"]
    assert isinstance(body, dict)
    user_content = body["messages"][1]["content"]
    assert isinstance(user_content, list)
    text = user_content[0]["text"]
    assert "Response format constraints" in text
    assert "字段A" in text and "字段B" in text
    assert "no extra/missing keys" in text
