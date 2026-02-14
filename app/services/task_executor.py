from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
import json
from pathlib import Path
import time
from typing import Any

import fitz

from app.config import get_settings
from app.services.config_manager import ModelConfig, config_manager
from app.services.metrics import add_pdf_pages
from app.services.model_client import ModelCallResult, ModelClientError, model_client
from app.services.pdf_processor import (
    build_route_plan,
    merge_page_images,
    render_pdf_pages,
    resolve_page_indices,
)
from app.services.result_aggregator import aggregate_route_outputs, parse_output_text
from app.services.task_processing_utils import (
    _build_final_structuring_prompt,
    _is_final_structuring_enabled,
    _merge_usages,
    _normalize_output,
    _normalize_parsed_output,
    _resolve_route_output_key,
)


@dataclass(frozen=True)
class _PreparedRouteSubtask:
    index: int
    config_name: str
    output_key: str
    selected_pages: list[int]
    config: ModelConfig
    images: list[bytes]


@dataclass(frozen=True)
class _CompletedRouteSubtask:
    index: int
    output_key: str
    output_value: dict[str, Any] | list[Any] | str | None
    raw_output: str
    usage: dict[str, int] | None
    detail: dict[str, Any]


def _get_pdf_total_pages(pdf_path: Path) -> int:
    with fitz.open(pdf_path) as doc:
        return doc.page_count


def _resolve_page_indices_lenient(
    use_pdf_pages: list[int | str] | None,
    total_pages: int,
) -> list[int]:
    if total_pages <= 0:
        raise ModelClientError("PDF has no pages")
    if use_pdf_pages is None:
        return list(range(total_pages))

    resolved: list[int] = []
    seen: set[int] = set()
    for spec in use_pdf_pages:
        try:
            parsed = resolve_page_indices(use_pdf_pages=[spec], total_pages=total_pages)
        except Exception:
            continue
        for page in parsed:
            if page not in seen:
                seen.add(page)
                resolved.append(page)
    if resolved:
        return resolved
    raise ModelClientError(f"No valid PDF pages found in spec: {use_pdf_pages}")


def invoke_model(
    config_name: str,
    config: ModelConfig,
    file_name: str,
    temp_file_path: Path,
    payload_size: int,
    images: list[bytes],
    enforce_response_format_prompt: bool = True,
) -> ModelCallResult:
    return model_client.invoke_document(
        config_name=config_name,
        config=config,
        file_name=file_name,
        temp_file_path=str(temp_file_path),
        payload_size=payload_size,
        image_payloads=images,
        enforce_response_format_prompt=enforce_response_format_prompt,
    )


def _override_config_api_key(config: ModelConfig, request_model_api_key: str | None) -> ModelConfig:
    if not request_model_api_key:
        return config
    return ModelConfig(
        args=config.args.model_copy(update={"apikey": request_model_api_key}),
        response_format=config.response_format,
    )


def invoke_final_structuring(
    config_name: str,
    config: ModelConfig,
    file_name: str,
    temp_file_path: Path,
    payload_size: int,
    extracted_payload: dict[str, Any] | list[Any] | str,
) -> ModelCallResult:
    setting = config.args.final_llm_structuring
    if not setting or not setting.enabled or not setting.model:
        raise ModelClientError("final_llm_structuring is not enabled")

    base_prompt = setting.prompt or "Convert extracted OCR results into strict JSON."
    prompt = _build_final_structuring_prompt(
        base_prompt=base_prompt,
        extracted_payload=extracted_payload,
        response_format=config.response_format,
    )
    struct_args = config.args.model_copy(
        update={
            "model": setting.model,
            "use_system_prompt_content": (
                "You are a strict JSON formatter. "
                "Return exactly one JSON object and never output markdown."
            ),
            "use_prompt_content": True,
            "prompt": prompt,
            "use_pdf_pages": None,
            "route_rules": None,
            "final_llm_structuring": None,
            "prefer_free_fallback": False,
        },
    )
    struct_config = ModelConfig(
        args=struct_args,
        response_format=config.response_format,
    )
    return invoke_model(
        config_name=f"{config_name}::final_structure",
        config=struct_config,
        file_name=file_name,
        temp_file_path=temp_file_path,
        payload_size=payload_size,
        images=[],
    )


def prepare_single_document_images(file_name: str, temp_file_path: Path, config: ModelConfig) -> list[bytes]:
    suffix = Path(file_name).suffix.lower()
    if suffix in {".jpg", ".jpeg", ".png", ".webp"}:
        return [temp_file_path.read_bytes()]
    if suffix != ".pdf":
        raise ModelClientError(f"Unsupported document type for model input: {file_name}")

    total_pages = _get_pdf_total_pages(temp_file_path)
    selected_pages = _resolve_page_indices_lenient(config.args.use_pdf_pages, total_pages=total_pages)
    rendered = render_pdf_pages(pdf_path=temp_file_path, use_pdf_pages=selected_pages)
    add_pdf_pages(len(rendered.page_indices))
    if not rendered.images:
        raise ModelClientError("PDF rendered no pages")
    if len(rendered.images) == 1:
        # Keep original rendered PNG for single-page tasks to avoid JPEG loss.
        return [rendered.images[0]]
    merged = merge_page_images(images=rendered.images, max_pixels=2_500_000)
    return [merged.image]


def _resolve_subtask_pages(
    *,
    route_pages: list[int],
    parent_scope_pages: list[int],
    total_pages: int,
    sub_config: ModelConfig,
    ) -> list[int]:
    if route_pages:
        return route_pages

    raw_sub_pages = sub_config.args.use_pdf_pages
    if raw_sub_pages is None:
        return route_pages

    # Route child can override page selection; keep it constrained in parent scope.
    resolved_sub_pages = _resolve_page_indices_lenient(raw_sub_pages, total_pages=total_pages)
    scope = set(parent_scope_pages)
    scoped_pages = [page for page in resolved_sub_pages if page in scope]
    if not scoped_pages:
        raise ModelClientError(
            "Route sub-config pages are outside route scope: "
            f"sub_pages={resolved_sub_pages}, route_scope={parent_scope_pages}",
        )
    return scoped_pages


def _invoke_route_subtask(
    *,
    prepared: _PreparedRouteSubtask,
    file_name: str,
    temp_file_path: Path,
    payload_size: int,
    use_final_structuring: bool,
) -> _CompletedRouteSubtask:
    sub_start = time.perf_counter()
    call_result = invoke_model(
        config_name=prepared.config_name,
        config=prepared.config,
        file_name=file_name,
        temp_file_path=temp_file_path,
        payload_size=payload_size,
        images=prepared.images,
        # Route subtasks should still follow their own response_format when present.
        enforce_response_format_prompt=bool(prepared.config.response_format),
    )

    if use_final_structuring:
        parsed = parse_output_text(call_result.content)
        output_value: dict[str, Any] | list[Any] | str = parsed if parsed is not None else call_result.content
    else:
        normalized_output = _normalize_output(
            call_result=call_result,
            response_format=prepared.config.response_format,
            source_payload=call_result.content,
        )
        output_value = normalized_output if normalized_output is not None else call_result.content

    detail = {
        "stage": "extract",
        "config_name": prepared.config_name,
        "output_key": prepared.output_key,
        "model": call_result.model,
        "pages": prepared.selected_pages,
        "status": "success",
        "cost_ms": int((time.perf_counter() - sub_start) * 1000),
        "usage": call_result.usage,
    }
    return _CompletedRouteSubtask(
        index=prepared.index,
        output_key=prepared.output_key,
        output_value=output_value,
        raw_output=call_result.raw_output,
        usage=call_result.usage,
        detail=detail,
    )


def execute_single_task(
    file_name: str,
    config_name: str,
    config: ModelConfig,
    temp_file_path: Path,
    payload_size: int,
    request_model_api_key: str | None = None,
) -> tuple[dict[str, Any], str, dict[str, int] | None, list[dict[str, Any]]]:
    effective_config = _override_config_api_key(config, request_model_api_key=request_model_api_key)
    images = prepare_single_document_images(file_name=file_name, temp_file_path=temp_file_path, config=effective_config)
    use_final_structuring = _is_final_structuring_enabled(effective_config)
    usage_list: list[dict[str, int]] = []

    sub_start = time.perf_counter()
    call_result = invoke_model(
        config_name=config_name,
        config=effective_config,
        file_name=file_name,
        temp_file_path=temp_file_path,
        payload_size=payload_size,
        images=images,
        enforce_response_format_prompt=not use_final_structuring,
    )
    if call_result.usage:
        usage_list.append(call_result.usage)

    extracted_output = parse_output_text(call_result.content)
    extracted_payload: dict[str, Any] | list[Any] | str = (
        extracted_output if extracted_output is not None else call_result.content
    )
    subtask_detail = {
        "stage": "extract",
        "config_name": config_name,
        "model": call_result.model,
        "pages": [],
        "status": "success",
        "cost_ms": int((time.perf_counter() - sub_start) * 1000),
        "usage": call_result.usage,
    }
    result: dict[str, Any] = {
        "file_name": file_name,
        "config_name": config_name,
        "bytes": payload_size,
        "temp_file_used": str(temp_file_path),
        "model": call_result.model,
        "image_count": len(images),
        "output_text": call_result.content,
        "message": "Document processed by upstream model",
    }
    subtask_details = [subtask_detail]

    if not use_final_structuring:
        normalized_output = _normalize_parsed_output(
            parsed_output=extracted_output,
            response_format=effective_config.response_format,
            source_payload=extracted_payload,
        )
        if normalized_output is not None:
            result["output"] = normalized_output
        return result, call_result.raw_output, call_result.usage, subtask_details

    struct_setting = effective_config.args.final_llm_structuring
    assert struct_setting is not None
    struct_start = time.perf_counter()
    try:
        struct_result = invoke_final_structuring(
            config_name=config_name,
            config=effective_config,
            file_name=file_name,
            temp_file_path=temp_file_path,
            payload_size=payload_size,
            extracted_payload=extracted_payload,
        )
        if struct_result.usage:
            usage_list.append(struct_result.usage)
        normalized_output = _normalize_output(
            call_result=struct_result,
            response_format=effective_config.response_format,
            source_payload=extracted_payload,
        )
        if normalized_output is not None:
            result["output"] = normalized_output
        subtask_details.append(
            {
                "stage": "final_structure",
                "config_name": config_name,
                "model": struct_result.model,
                "pages": [],
                "status": "success",
                "cost_ms": int((time.perf_counter() - struct_start) * 1000),
                "usage": struct_result.usage,
            },
        )
        merged_usage = _merge_usages(usage_list)
        return (
            result,
            json.dumps(
                {
                    "extract": call_result.raw_output,
                    "final_structure": struct_result.raw_output,
                },
                ensure_ascii=False,
            ),
            merged_usage,
            subtask_details,
        )
    except Exception as exc:
        subtask_details.append(
            {
                "stage": "final_structure",
                "config_name": config_name,
                "pages": [],
                "status": "failed",
                "error": str(exc),
                "cost_ms": int((time.perf_counter() - struct_start) * 1000),
            },
        )
        if struct_setting.on_failure != "fallback_raw":
            raise

        # Fallback mode keeps first-stage extraction output without strict schema blocking.
        if extracted_output is not None:
            result["output"] = extracted_output
        merged_usage = _merge_usages(usage_list)
        return (
            result,
            json.dumps({"extract": call_result.raw_output}, ensure_ascii=False),
            merged_usage,
            subtask_details,
        )


def execute_route_task(
    file_name: str,
    config_name: str,
    config: ModelConfig,
    temp_file_path: Path,
    payload_size: int,
    request_model_api_key: str | None = None,
) -> tuple[dict[str, Any], str, dict[str, int] | None, list[dict[str, Any]]]:
    effective_config = _override_config_api_key(config, request_model_api_key=request_model_api_key)
    use_final_structuring = _is_final_structuring_enabled(effective_config)
    total_pages = _get_pdf_total_pages(temp_file_path)
    selected_pages = _resolve_page_indices_lenient(effective_config.args.use_pdf_pages, total_pages=total_pages)
    rendered = render_pdf_pages(pdf_path=temp_file_path, use_pdf_pages=selected_pages)
    add_pdf_pages(len(rendered.page_indices))
    page_to_image = {page: rendered.images[i] for i, page in enumerate(rendered.page_indices)}
    route_rules = [rule.model_dump(exclude_none=True) for rule in (effective_config.args.route_rules or [])]
    plan = build_route_plan(
        total_pages=rendered.total_pages,
        use_pdf_pages=selected_pages,
        route_rules=route_rules or None,
        default_config_name=config_name,
    )
    if effective_config.args.route_rules:
        # In explicit route mode, avoid implicit fallback to the route config itself.
        # This keeps routing deterministic and prevents accidental self-routing.
        plan = [item for item in plan if item.config_name != config_name]

    prepared_subtasks: list[_PreparedRouteSubtask] = []
    for index, item in enumerate(plan):
        sub_config = config_manager.get(item.config_name)
        if not sub_config:
            raise ModelClientError(f"Route sub-config not found: {item.config_name}")
        effective_sub_config = _override_config_api_key(sub_config, request_model_api_key=request_model_api_key)

        selected_pages = _resolve_subtask_pages(
            route_pages=item.page_indices,
            parent_scope_pages=rendered.page_indices,
            total_pages=rendered.total_pages,
            sub_config=effective_sub_config,
        )
        images = [page_to_image[page] for page in selected_pages if page in page_to_image]
        if not images:
            continue
        if effective_sub_config.args.use_pdf_mode == "merge" and len(images) > 1:
            images = [merge_page_images(images=images, max_pixels=2_500_000).image]

        output_key = _resolve_route_output_key(effective_config, item.config_name)
        prepared_subtasks.append(
            _PreparedRouteSubtask(
                index=index,
                config_name=item.config_name,
                output_key=output_key,
                selected_pages=selected_pages,
                config=effective_sub_config,
                images=images,
            ),
        )

    completed_subtasks: list[_CompletedRouteSubtask] = []
    if prepared_subtasks:
        worker_limit = max(1, get_settings().model_max_concurrent_requests)
        max_workers = min(worker_limit, len(prepared_subtasks))
        if max_workers == 1:
            for prepared in prepared_subtasks:
                completed_subtasks.append(
                    _invoke_route_subtask(
                        prepared=prepared,
                        file_name=file_name,
                        temp_file_path=temp_file_path,
                        payload_size=payload_size,
                        use_final_structuring=use_final_structuring,
                    ),
                )
        else:
            with ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="route-subtask") as executor:
                future_map = {
                    executor.submit(
                        _invoke_route_subtask,
                        prepared=prepared,
                        file_name=file_name,
                        temp_file_path=temp_file_path,
                        payload_size=payload_size,
                        use_final_structuring=use_final_structuring,
                    ): prepared
                    for prepared in prepared_subtasks
                }
                first_error: Exception | None = None
                for future in as_completed(future_map):
                    try:
                        completed_subtasks.append(future.result())
                    except Exception as exc:
                        if first_error is None:
                            first_error = exc
                if first_error is not None:
                    raise first_error

    completed_subtasks.sort(key=lambda item: item.index)
    subtask_outputs: list[tuple[str, dict[str, Any] | list[Any] | str | None]] = []
    subtask_details: list[dict[str, Any]] = []
    raw_output_map: dict[str, Any] = {}
    usage_list: list[dict[str, int]] = []
    for completed in completed_subtasks:
        subtask_outputs.append((completed.output_key, completed.output_value))
        raw_output_map[completed.output_key] = completed.raw_output
        if completed.usage:
            usage_list.append(completed.usage)
        subtask_details.append(completed.detail)

    aggregated_output = aggregate_route_outputs(subtask_outputs)
    normalized_route_output: dict[str, Any] | list[Any] | str | None
    if use_final_structuring:
        struct_setting = effective_config.args.final_llm_structuring
        assert struct_setting is not None
        struct_start = time.perf_counter()
        try:
            struct_result = invoke_final_structuring(
                config_name=config_name,
                config=effective_config,
                file_name=file_name,
                temp_file_path=temp_file_path,
                payload_size=payload_size,
                extracted_payload=aggregated_output,
            )
            raw_output_map["final_structure"] = struct_result.raw_output
            if struct_result.usage:
                usage_list.append(struct_result.usage)
            normalized_route_output = _normalize_output(
                call_result=struct_result,
                response_format=effective_config.response_format,
                source_payload=aggregated_output,
            )
            subtask_details.append(
                {
                    "stage": "final_structure",
                    "config_name": config_name,
                    "model": struct_result.model,
                    "pages": rendered.page_indices,
                    "status": "success",
                    "cost_ms": int((time.perf_counter() - struct_start) * 1000),
                    "usage": struct_result.usage,
                },
            )
        except Exception as exc:
            subtask_details.append(
                {
                    "stage": "final_structure",
                    "config_name": config_name,
                    "pages": rendered.page_indices,
                    "status": "failed",
                    "error": str(exc),
                    "cost_ms": int((time.perf_counter() - struct_start) * 1000),
                },
            )
            if struct_setting.on_failure != "fallback_raw":
                raise
            normalized_route_output = aggregated_output
    else:
        normalized_route_output = _normalize_parsed_output(
            parsed_output=aggregated_output,
            response_format=effective_config.response_format,
            source_payload=aggregated_output,
        )

    merged_usage = _merge_usages(usage_list)
    result = {
        "file_name": file_name,
        "config_name": config_name,
        "bytes": payload_size,
        "temp_file_used": str(temp_file_path),
        "route_plan_size": len(plan),
        "image_count": len(rendered.images),
        "message": "Document processed in route mode",
        "output": normalized_route_output,
        "route_output": aggregated_output,
    }
    return (
        result,
        json.dumps(raw_output_map, ensure_ascii=False),
        merged_usage,
        subtask_details,
    )
