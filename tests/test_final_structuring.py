from pathlib import Path
import threading

import pytest

from app.api import tasks as tasks_api
from app.services.config_manager import ModelConfig
from app.services.model_client import ModelCallResult
from app.services.pdf_processor import MergeImageResult, PdfRenderResult


def _build_config() -> ModelConfig:
    return ModelConfig.model_validate(
        {
            "_args": {
                "model": "deepseek/deepseek-ocr-2",
                "final_llm_structuring": {
                    "enabled": True,
                    "model": "bytedance-seed/seed-1.6-flash",
                    "prompt": "请结构化结果",
                },
            },
            "response_format": {
                "order_no": None,
                "buyer_name": None,
                "seller_name": None,
            },
        },
    )


def test_build_final_structuring_prompt_contains_required_rules() -> None:
    prompt = tasks_api._build_final_structuring_prompt(
        base_prompt="请结构化结果",
        extracted_payload={"page_1": {"order_no": "A-1"}},
        response_format={"order_no": None, "buyer_name": None, "seller_name": None},
    )

    assert "Required keys: order_no, buyer_name, seller_name" in prompt
    assert "Use null only when a value truly cannot be found." in prompt
    assert "Field alias hints" in prompt
    assert "甲方" in prompt
    assert "Input extracted results" in prompt


def test_invoke_final_structuring_uses_final_model_and_disables_free_fallback(
    monkeypatch,
) -> None:
    config = _build_config()
    captured: dict[str, object] = {}

    def _fake_invoke_model(**kwargs) -> ModelCallResult:
        captured.update(kwargs)
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"order_no":"A-1","buyer_name":"B","seller_name":"S"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model)
    result = tasks_api._invoke_final_structuring(
        config_name="Invoice_Route_Demo",
        config=config,
        file_name="demo.pdf",
        temp_file_path=Path("tmp/uploads/demo.pdf"),
        payload_size=123,
        extracted_payload={"page_1": "text"},
    )

    assert result.model == "bytedance-seed/seed-1.6-flash"
    struct_config = captured["config"]
    assert isinstance(struct_config, ModelConfig)
    assert struct_config.args.model == "bytedance-seed/seed-1.6-flash"
    assert struct_config.args.use_prompt_content is True
    assert getattr(struct_config.args, "prefer_free_fallback", True) is False


def test_single_task_with_final_structuring_skips_first_stage_response_format_prompt(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = _build_config()
    dummy_file = tmp_path / "demo.pdf"
    dummy_file.write_bytes(b"%PDF-1.4")

    captured: dict[str, object] = {}

    monkeypatch.setattr(tasks_api.task_executor, "prepare_single_document_images", lambda **_kwargs: [b"img"])

    def _fake_invoke_model(**kwargs) -> ModelCallResult:
        captured.update(kwargs)
        return ModelCallResult(
            model="deepseek/deepseek-ocr-2",
            content='{"raw":"ok"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage={"prompt_tokens": 8, "completion_tokens": 4},
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model)
    monkeypatch.setattr(
        tasks_api.task_executor,
        "invoke_final_structuring",
        lambda **_kwargs: ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"order_no":"A-1","buyer_name":"B","seller_name":"S"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        ),
    )

    result, raw_output, usage, subtask_details = tasks_api._execute_single_task(
        file_name="demo.pdf",
        config_name="Invoice_Route_Demo",
        config=config,
        temp_file_path=dummy_file,
        payload_size=100,
    )

    assert result["output"]["order_no"] == "A-1"
    assert captured["enforce_response_format_prompt"] is False
    assert isinstance(raw_output, str)
    assert usage is not None
    assert len(subtask_details) == 2


def test_extract_response_candidates_maps_party_name_from_contract_text() -> None:
    source = "甲方（用人单位）名称：长沙某信息有限公司\n签订日期：2026年2月12日"
    candidates = tasks_api._extract_response_candidates(
        source_payload=source,
        target_keys=["order_no", "buyer_name", "seller_name"],
    )

    assert candidates.get("seller_name") == "长沙某信息有限公司"
    assert "buyer_name" not in candidates


def test_normalize_parsed_output_fills_null_fields_from_source_payload() -> None:
    normalized = tasks_api._normalize_parsed_output(
        parsed_output={"order_no": None, "buyer_name": None, "seller_name": None},
        response_format={"order_no": None, "buyer_name": None, "seller_name": None},
        source_payload="甲方（用人单位）名称：长沙某信息有限公司",
    )

    assert isinstance(normalized, dict)
    assert normalized["seller_name"] == "长沙某信息有限公司"


def test_extract_response_candidates_supports_json_like_text() -> None:
    candidates = tasks_api._extract_response_candidates(
        source_payload='{"甲方名称":"长沙某信息有限公司","乙方姓名":"李四"}',
        target_keys=["buyer_name", "seller_name"],
    )

    assert candidates["seller_name"] == "长沙某信息有限公司"
    assert candidates["buyer_name"] == "李四"


def test_sanitize_candidate_value_rejects_garbage_tokens() -> None:
    assert tasks_api._sanitize_candidate_value('"\\\"\\\"}\\\"') is None
    assert tasks_api._sanitize_candidate_value("Return JSON only and include keys: {...}") is None


def test_normalize_parsed_output_replaces_low_quality_name_values() -> None:
    normalized = tasks_api._normalize_parsed_output(
        parsed_output={
            "order_no": None,
            "buyer_name": "甲方经营场所、甲方及其关联公司经营场所或甲方及其关联公司下属门店（包含集团总部、各战区、省（子）公司等）",
            "seller_name": "甲方经营场所、甲方及其关联公司经营场所或甲方及其关联公司下属门店（包含集团总部、各战区、省（子）公司等）",
        },
        response_format={"order_no": None, "buyer_name": None, "seller_name": None},
        source_payload="甲方（用人单位）名称：长沙某信息有限公司\n乙方姓名：李四",
    )

    assert isinstance(normalized, dict)
    assert normalized["seller_name"] == "长沙某信息有限公司"
    assert normalized["buyer_name"] == "李四"


def test_normalize_parsed_output_without_response_format_falls_back_to_document_text() -> None:
    normalized = tasks_api._normalize_parsed_output(
        parsed_output=None,
        response_format=None,
        source_payload="这是原始OCR文档文本",
    )

    assert normalized == "这是原始OCR文档文本"


def test_single_task_without_response_format_uses_json_or_text_output(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = ModelConfig.model_validate({"_args": {"model": "bytedance-seed/seed-1.6-flash"}})
    dummy_file = tmp_path / "demo.png"
    dummy_file.write_bytes(b"\x89PNG\r\n\x1a\n")

    monkeypatch.setattr(tasks_api.task_executor, "prepare_single_document_images", lambda **_kwargs: [b"img"])

    def _fake_invoke_model_json(**_kwargs) -> ModelCallResult:
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"k":"v"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage=None,
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model_json)
    json_result, *_ = tasks_api._execute_single_task(
        file_name="demo.png",
        config_name="NoSchema_Config",
        config=config,
        temp_file_path=dummy_file,
        payload_size=100,
    )
    assert json_result["output"] == {"k": "v"}

    def _fake_invoke_model_text(**_kwargs) -> ModelCallResult:
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content="纯文本OCR结果",
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage=None,
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model_text)
    text_result, *_ = tasks_api._execute_single_task(
        file_name="demo.png",
        config_name="NoSchema_Config",
        config=config,
        temp_file_path=dummy_file,
        payload_size=100,
    )
    assert text_result["output"] == "纯文本OCR结果"


def test_prepare_single_document_images_keeps_single_page_png(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    config = _build_config()
    dummy_pdf = tmp_path / "demo.pdf"
    dummy_pdf.write_bytes(b"%PDF-1.4")

    monkeypatch.setattr(
        tasks_api.task_executor,
        "render_pdf_pages",
        lambda **_kwargs: PdfRenderResult(total_pages=1, page_indices=[0], images=[b"png-one-page"]),
    )
    monkeypatch.setattr(tasks_api.task_executor, "_get_pdf_total_pages", lambda _path: 1)
    merge_called = {"value": False}

    def _merge_page_images(**_kwargs):
        merge_called["value"] = True
        raise AssertionError("merge_page_images should not be called for single-page PDF")

    monkeypatch.setattr(tasks_api.task_executor, "merge_page_images", _merge_page_images)

    images = tasks_api._prepare_single_document_images(
        file_name="demo.pdf",
        temp_file_path=dummy_pdf,
        config=config,
    )

    assert images == [b"png-one-page"]
    assert merge_called["value"] is False


def test_extract_response_candidates_rejects_long_sentence_for_name_fields() -> None:
    source = "工作地点范围：甲方经营场所、甲方及其关联公司经营场所或甲方及其关联公司下属门店（包含集团总部、各战区、省（子）公司等）"
    candidates = tasks_api._extract_response_candidates(
        source_payload=source,
        target_keys=["buyer_name", "seller_name"],
    )

    assert "seller_name" not in candidates
    assert "buyer_name" not in candidates


def test_route_task_merges_three_pages_per_subroute_when_merge_mode_enabled(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    route_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "route",
                "use_pdf_pages": [0, 1, 2],
                "route_rules": [
                    {"pages": [0, 1, 2], "config": "page1", "output_key": "page_1"},
                    {"pages": [0, 1, 2], "config": "page2", "output_key": "page_2"},
                ],
            },
        },
    )
    sub_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "merge",
                "use_pdf_pages": [0, 1, 2],
            },
        },
    )
    config_map = {"page1": sub_config, "page2": sub_config}
    monkeypatch.setattr(tasks_api.task_executor.config_manager, "get", lambda name: config_map.get(name))

    monkeypatch.setattr(
        tasks_api.task_executor,
        "render_pdf_pages",
        lambda **_kwargs: PdfRenderResult(
            total_pages=3,
            page_indices=[0, 1, 2],
            images=[b"img-0", b"img-1", b"img-2"],
        ),
    )
    monkeypatch.setattr(tasks_api.task_executor, "_get_pdf_total_pages", lambda _path: 3)
    merge_call_count = {"value": 0}

    def _fake_merge_page_images(*, images, max_pixels):
        assert len(images) == 3
        assert max_pixels == 2_500_000
        merge_call_count["value"] += 1
        return MergeImageResult(image=b"merged", width=100, height=100, downsampled=False)

    monkeypatch.setattr(tasks_api.task_executor, "merge_page_images", _fake_merge_page_images)

    invoke_calls: list[dict[str, int]] = []

    def _fake_invoke_model(**kwargs) -> ModelCallResult:
        invoke_calls.append({"image_count": len(kwargs["images"])})
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"text":"ok"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage=None,
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model)

    dummy_file = tmp_path / "demo.pdf"
    dummy_file.write_bytes(b"%PDF-1.4")

    result, _raw_output, _usage, subtask_details = tasks_api._execute_route_task(
        file_name="demo.pdf",
        config_name="Invoice_Route_Demo",
        config=route_config,
        temp_file_path=dummy_file,
        payload_size=100,
    )

    assert merge_call_count["value"] == 2
    assert invoke_calls == [{"image_count": 1}, {"image_count": 1}]
    assert result["route_plan_size"] == 2
    assert subtask_details[0]["pages"] == [0, 1, 2]
    assert subtask_details[1]["pages"] == [0, 1, 2]


def test_route_rules_pages_take_precedence_over_sub_config_pages(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    route_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "route",
                "use_pdf_pages": [0, 1, 2],
                "route_rules": [
                    {"pages": [0], "config": "page1", "output_key": "page_1"},
                    {"pages": [1], "config": "page2", "output_key": "page_2"},
                ],
            },
        },
    )
    sub_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "merge",
                "use_pdf_pages": [0, 1, 2],
            },
        },
    )
    config_map = {"page1": sub_config, "page2": sub_config}
    monkeypatch.setattr(tasks_api.task_executor.config_manager, "get", lambda name: config_map.get(name))
    monkeypatch.setattr(
        tasks_api.task_executor,
        "render_pdf_pages",
        lambda **_kwargs: PdfRenderResult(
            total_pages=3,
            page_indices=[0, 1, 2],
            images=[b"img-0", b"img-1", b"img-2"],
        ),
    )
    monkeypatch.setattr(tasks_api.task_executor, "_get_pdf_total_pages", lambda _path: 3)
    merge_called = {"value": 0}

    def _fake_merge_page_images(*, images, max_pixels):
        merge_called["value"] += 1
        return MergeImageResult(image=b"merged", width=100, height=100, downsampled=False)

    monkeypatch.setattr(tasks_api.task_executor, "merge_page_images", _fake_merge_page_images)
    invoke_calls: list[dict[str, int]] = []

    def _fake_invoke_model(**kwargs) -> ModelCallResult:
        invoke_calls.append({"image_count": len(kwargs["images"])})
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"text":"ok"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage=None,
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model)

    dummy_file = tmp_path / "demo.pdf"
    dummy_file.write_bytes(b"%PDF-1.4")

    _result, _raw_output, _usage, subtask_details = tasks_api._execute_route_task(
        file_name="demo.pdf",
        config_name="Invoice_Route_Demo",
        config=route_config,
        temp_file_path=dummy_file,
        payload_size=100,
    )

    assert merge_called["value"] == 0
    assert invoke_calls == [{"image_count": 1}, {"image_count": 1}]
    assert subtask_details[0]["pages"] == [0]
    assert subtask_details[1]["pages"] == [1]


def test_route_subtasks_run_in_parallel(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    route_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "route",
                "use_pdf_pages": [0, 1],
                "route_rules": [
                    {"pages": [0], "config": "page1", "output_key": "page_1"},
                    {"pages": [1], "config": "page2", "output_key": "page_2"},
                ],
            },
        },
    )
    sub_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "merge",
            },
        },
    )
    config_map = {"page1": sub_config, "page2": sub_config}
    monkeypatch.setattr(tasks_api.task_executor.config_manager, "get", lambda name: config_map.get(name))
    monkeypatch.setattr(
        tasks_api.task_executor,
        "render_pdf_pages",
        lambda **_kwargs: PdfRenderResult(
            total_pages=2,
            page_indices=[0, 1],
            images=[b"img-0", b"img-1"],
        ),
    )
    monkeypatch.setattr(tasks_api.task_executor, "_get_pdf_total_pages", lambda _path: 2)

    both_started = threading.Event()
    lock = threading.Lock()
    started = {"value": 0}

    def _fake_invoke_model(**_kwargs) -> ModelCallResult:
        with lock:
            started["value"] += 1
            if started["value"] >= 2:
                both_started.set()
        assert both_started.wait(timeout=0.5), "route subtasks should execute concurrently"
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"text":"ok"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage=None,
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model)

    dummy_file = tmp_path / "demo.pdf"
    dummy_file.write_bytes(b"%PDF-1.4")

    result, _raw_output, _usage, subtask_details = tasks_api._execute_route_task(
        file_name="demo.pdf",
        config_name="Invoice_Route_Demo",
        config=route_config,
        temp_file_path=dummy_file,
        payload_size=100,
    )

    assert started["value"] == 2
    assert result["route_plan_size"] == 2
    assert len(subtask_details) == 2


def test_request_header_api_key_is_forwarded_to_subtasks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    route_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "route",
                "use_pdf_pages": [0, 1],
                "route_rules": [
                    {"pages": [0], "config": "page1", "output_key": "page_1"},
                    {"pages": [1], "config": "page2", "output_key": "page_2"},
                ],
            },
        },
    )
    sub_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "merge",
            },
        },
    )
    config_map = {"page1": sub_config, "page2": sub_config}
    monkeypatch.setattr(tasks_api.task_executor.config_manager, "get", lambda name: config_map.get(name))
    monkeypatch.setattr(
        tasks_api.task_executor,
        "render_pdf_pages",
        lambda **_kwargs: PdfRenderResult(
            total_pages=2,
            page_indices=[0, 1],
            images=[b"img-0", b"img-1"],
        ),
    )
    monkeypatch.setattr(tasks_api.task_executor, "_get_pdf_total_pages", lambda _path: 2)

    captured_keys: list[str | None] = []

    def _fake_invoke_model(**kwargs) -> ModelCallResult:
        captured_keys.append(kwargs["config"].args.apikey)
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"text":"ok"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage=None,
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model)

    dummy_file = tmp_path / "demo.pdf"
    dummy_file.write_bytes(b"%PDF-1.4")

    tasks_api._execute_route_task(
        file_name="demo.pdf",
        config_name="Invoice_Route_Demo",
        config=route_config,
        temp_file_path=dummy_file,
        payload_size=100,
        request_model_api_key="test-header-key",
    )

    assert captured_keys == ["test-header-key", "test-header-key"]


def test_route_subtask_enforces_response_format_prompt_when_sub_config_has_schema(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    route_config = ModelConfig.model_validate(
        {
            "_args": {
                "model": "bytedance-seed/seed-1.6-flash",
                "use_pdf_mode": "route",
                "use_pdf_pages": [0],
                "route_rules": [{"pages": [0], "config": "page1", "output_key": "page_1"}],
            },
        },
    )
    sub_config = ModelConfig.model_validate(
        {
            "_args": {"model": "bytedance-seed/seed-1.6-flash", "use_pdf_mode": "merge"},
            "response_format": {"字段A": None},
        },
    )
    monkeypatch.setattr(tasks_api.task_executor.config_manager, "get", lambda _name: sub_config)
    monkeypatch.setattr(
        tasks_api.task_executor,
        "render_pdf_pages",
        lambda **_kwargs: PdfRenderResult(total_pages=1, page_indices=[0], images=[b"img-0"]),
    )
    monkeypatch.setattr(tasks_api.task_executor, "_get_pdf_total_pages", lambda _path: 1)

    captured: dict[str, object] = {}

    def _fake_invoke_model(**kwargs) -> ModelCallResult:
        captured["enforce_response_format_prompt"] = kwargs["enforce_response_format_prompt"]
        return ModelCallResult(
            model="bytedance-seed/seed-1.6-flash",
            content='{"字段A":"ok"}',
            raw_output='{"choices":[{"message":{"content":"ok"}}]}',
            usage=None,
        )

    monkeypatch.setattr(tasks_api.task_executor, "invoke_model", _fake_invoke_model)

    dummy_file = tmp_path / "demo.pdf"
    dummy_file.write_bytes(b"%PDF-1.4")

    tasks_api._execute_route_task(
        file_name="demo.pdf",
        config_name="Invoice_Route_Demo",
        config=route_config,
        temp_file_path=dummy_file,
        payload_size=100,
    )

    assert captured["enforce_response_format_prompt"] is True
