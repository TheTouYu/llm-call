from __future__ import annotations

from pathlib import Path
import time
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Body, File, Form, Header, HTTPException, Query, UploadFile

from app.config import get_settings
from app.schemas import (
    ConfigDeleteResponse,
    ConfigDetailResponse,
    ConfigListResponse,
    ConfigUpsertResponse,
    ModelListResponse,
    ProcessAsyncAcceptedResponse,
    ProcessSuccessCompactResponse,
    ProcessSuccessResponse,
    TaskQueryCompactResponse,
    TaskQueryResponse,
)
from app.services.config_manager import ConfigLoadError, ModelConfig, config_manager
from app.services.file_storage import temp_file_manager
from app.services.model_client import ModelCircuitOpenError, ModelClientError, model_client
from app.services.metrics import record_task_result
from app.services.request_context import (
    get_trace_id,
    reset_task_id,
    reset_trace_id,
    set_task_id,
    set_trace_id,
)
from app.services.structured_logging import get_logger, log_event
from app.services.task_store import TaskRecord, task_store
from app.services import task_executor
from app.services.task_processing_utils import (
    _build_final_structuring_prompt,
    _extract_response_candidates,
    _is_route_pdf_task,
    _normalize_parsed_output,
    _sanitize_candidate_value,
)


router = APIRouter(prefix="/api/v1", tags=["tasks"])
logger = get_logger("app.task")

ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}
ALLOWED_CONTENT_TYPES = {"image/jpeg", "image/png", "application/pdf"}


def _raise_bad_request(error_code: str, message: str) -> None:
    raise HTTPException(
        status_code=400,
        detail={
            "error_code": error_code,
            "error_message": message,
        },
    )


def _validate_upload(file_name: str, content_type: str | None, payload: bytes) -> None:
    settings = get_settings()
    suffix = Path(file_name).suffix.lower()
    if suffix not in ALLOWED_EXTENSIONS and content_type not in ALLOWED_CONTENT_TYPES:
        _raise_bad_request("INVALID_FILE_TYPE", f"Unsupported file type: {file_name}")
    if not payload:
        _raise_bad_request("EMPTY_FILE", "Uploaded file is empty")
    if len(payload) > settings.max_file_size_bytes:
        _raise_bad_request(
            "FILE_TOO_LARGE",
            f"File exceeds {settings.max_file_size_mb}MB limit",
        )


def _execute_task(
    task_id: str,
    file_name: str,
    config_name: str | None,
    temp_file_path: Path,
    request_model_api_key: str | None,
) -> TaskRecord:
    start_at = time.perf_counter()
    log_event(logger, "task.started", task_id=task_id, file_name=file_name, config_name=config_name)
    task = task_store.set_status(task_id, "processing")
    if not task:
        log_event(logger, "task.missing", task_id=task_id)
        raise RuntimeError(f"Task not found: {task_id}")

    config = config_manager.get(config_name or "")
    if not config:
        cost_ms = int((time.perf_counter() - start_at) * 1000)
        task_store.finish_failed(task_id=task_id, error=f"Config not found: {config_name}", cost_ms=cost_ms)
        log_event(logger, "task.failed", task_id=task_id, cost_ms=cost_ms, error=f"Config not found: {config_name}")
        raise ModelClientError(f"Config not found: {config_name}")

    payload_size = temp_file_path.stat().st_size
    try:
        if _is_route_pdf_task(file_name=file_name, config=config):
            result, raw_output, usage, subtask_details = _execute_route_task(
                file_name=file_name,
                config_name=config_name or "",
                config=config,
                temp_file_path=temp_file_path,
                payload_size=payload_size,
                request_model_api_key=request_model_api_key,
            )
        else:
            result, raw_output, usage, subtask_details = _execute_single_task(
                file_name=file_name,
                config_name=config_name or "",
                config=config,
                temp_file_path=temp_file_path,
                payload_size=payload_size,
                request_model_api_key=request_model_api_key,
            )
    except Exception as exc:
        cost_ms = int((time.perf_counter() - start_at) * 1000)
        task_store.finish_failed(task_id=task_id, error=str(exc), cost_ms=cost_ms)
        record_task_result(status="failed", cost_ms=cost_ms)
        log_event(logger, "task.failed", task_id=task_id, cost_ms=cost_ms, error=str(exc))
        raise

    cost_ms = int((time.perf_counter() - start_at) * 1000)
    finished = task_store.finish_success(
        task_id=task_id,
        result=result,
        raw_output=raw_output,
        usage=usage,
        subtask_details=subtask_details,
        cost_ms=cost_ms,
    )
    if not finished:
        raise RuntimeError(f"Task not found: {task_id}")
    record_task_result(status="success", cost_ms=cost_ms)
    log_event(logger, "task.success", task_id=task_id, cost_ms=cost_ms, config_name=config_name)
    return finished


def _execute_single_task(
    file_name: str,
    config_name: str,
    config: ModelConfig,
    temp_file_path: Path,
    payload_size: int,
    request_model_api_key: str | None = None,
) -> tuple[dict[str, Any], str, dict[str, int] | None, list[dict[str, Any]]]:
    return task_executor.execute_single_task(
        file_name=file_name,
        config_name=config_name,
        config=config,
        temp_file_path=temp_file_path,
        payload_size=payload_size,
        request_model_api_key=request_model_api_key,
    )


def _execute_route_task(
    file_name: str,
    config_name: str,
    config: ModelConfig,
    temp_file_path: Path,
    payload_size: int,
    request_model_api_key: str | None = None,
) -> tuple[dict[str, Any], str, dict[str, int] | None, list[dict[str, Any]]]:
    return task_executor.execute_route_task(
        file_name=file_name,
        config_name=config_name,
        config=config,
        temp_file_path=temp_file_path,
        payload_size=payload_size,
        request_model_api_key=request_model_api_key,
    )


def _invoke_model(
    config_name: str,
    config: ModelConfig,
    file_name: str,
    temp_file_path: Path,
    payload_size: int,
    images: list[bytes],
    enforce_response_format_prompt: bool = True,
):
    return task_executor.invoke_model(
        config_name=config_name,
        config=config,
        file_name=file_name,
        temp_file_path=temp_file_path,
        payload_size=payload_size,
        images=images,
        enforce_response_format_prompt=enforce_response_format_prompt,
    )


def _invoke_final_structuring(
    config_name: str,
    config: ModelConfig,
    file_name: str,
    temp_file_path: Path,
    payload_size: int,
    extracted_payload: dict[str, Any] | list[Any] | str,
):
    return task_executor.invoke_final_structuring(
        config_name=config_name,
        config=config,
        file_name=file_name,
        temp_file_path=temp_file_path,
        payload_size=payload_size,
        extracted_payload=extracted_payload,
    )


def _prepare_single_document_images(file_name: str, temp_file_path: Path, config: ModelConfig) -> list[bytes]:
    return task_executor.prepare_single_document_images(
        file_name=file_name,
        temp_file_path=temp_file_path,
        config=config,
    )


def _run_task_background(
    task_id: str,
    file_name: str,
    config_name: str | None,
    temp_file_path: Path,
    trace_id: str | None,
    request_model_api_key: str | None,
) -> None:
    trace_token = set_trace_id(trace_id)
    task_token = set_task_id(task_id)
    try:
        _execute_task(
            task_id=task_id,
            file_name=file_name,
            config_name=config_name,
            temp_file_path=temp_file_path,
            request_model_api_key=request_model_api_key,
        )
    except Exception:
        # `_execute_task` has already persisted final failed state.
        pass
    finally:
        reset_task_id(task_token)
        reset_trace_id(trace_token)
        temp_file_manager.cleanup(temp_file_path)


def _as_task_response(task: TaskRecord, debug: bool) -> TaskQueryCompactResponse | TaskQueryResponse:
    if debug:
        return TaskQueryResponse(
            task_id=task.task_id,
            status=task.status,
            config_name=task.config_name,
            file_name=task.file_name,
            result=task.result,
            raw_output=task.raw_output,
            usage=task.usage,
            subtask_details=task.subtask_details,
            error=task.error,
            cost_ms=task.cost_ms,
            created_at=task.created_at,
            updated_at=task.updated_at,
        )
    return TaskQueryCompactResponse(
        task_id=task.task_id,
        status=task.status,
        config_name=task.config_name,
        file_name=task.file_name,
        result=task.result,
        error=task.error,
        cost_ms=task.cost_ms,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


@router.post(
    "/process",
    response_model=ProcessSuccessCompactResponse | ProcessSuccessResponse | ProcessAsyncAcceptedResponse,
)
async def process_file(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    config_name: str | None = Form(default=None),
    sync: bool = Form(default=True),
    debug: bool = Form(default=False),
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
) -> ProcessSuccessCompactResponse | ProcessSuccessResponse | ProcessAsyncAcceptedResponse:
    request_model_api_key = (x_api_key or "").strip() or None
    if request_model_api_key is None:
        _raise_bad_request("MISSING_MODEL_API_KEY", "Header X-Api-Key is required")

    payload = await file.read()
    file_name = file.filename or "unknown"
    _validate_upload(file_name=file_name, content_type=file.content_type, payload=payload)
    temp_file_path = temp_file_manager.save_bytes(file_name=file_name, payload=payload)
    try:
        resolved_config = config_manager.resolve_name(file_name=file_name, requested_name=config_name)
    except ConfigLoadError as exc:
        temp_file_manager.cleanup(temp_file_path)
        _raise_bad_request("CONFIG_NOT_FOUND", str(exc))

    task = task_store.create_task(file_name=file_name, config_name=resolved_config)
    set_task_id(task.task_id)
    if sync:
        try:
            finished = _execute_task(
                task_id=task.task_id,
                file_name=task.file_name,
                config_name=resolved_config,
                temp_file_path=temp_file_path,
                request_model_api_key=request_model_api_key,
            )
        except ModelCircuitOpenError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "error_code": "MODEL_CIRCUIT_OPEN",
                    "error_message": str(exc),
                },
            ) from exc
        except ModelClientError as exc:
            raise HTTPException(
                status_code=502,
                detail={
                    "error_code": "MODEL_CALL_FAILED",
                    "error_message": str(exc),
                },
            ) from exc
        finally:
            temp_file_manager.cleanup(temp_file_path)
        if debug:
            return ProcessSuccessResponse(
                task_id=finished.task_id,
                status="success",
                result=finished.result or {},
                raw_output=finished.raw_output,
                usage=finished.usage,
                subtask_details=finished.subtask_details,
                cost_ms=finished.cost_ms or 0,
            )
        return ProcessSuccessCompactResponse(
            task_id=finished.task_id,
            status="success",
            result=finished.result or {},
            cost_ms=finished.cost_ms or 0,
        )

    background_tasks.add_task(
        _run_task_background,
        task.task_id,
        task.file_name,
        resolved_config,
        temp_file_path,
        get_trace_id(),
        request_model_api_key,
    )
    return ProcessAsyncAcceptedResponse(
        task_id=task.task_id,
        status="processing",
        message="任务已提交，请通过查询接口获取结果",
    )


@router.get("/tasks/{task_id}", response_model=TaskQueryCompactResponse | TaskQueryResponse)
async def get_task(task_id: str, debug: bool = Query(default=False)) -> TaskQueryCompactResponse | TaskQueryResponse:
    task = task_store.get(task_id)
    if not task:
        raise HTTPException(
            status_code=404,
            detail={
                "error_code": "TASK_NOT_FOUND",
                "error_message": f"Task not found: {task_id}",
            },
        )
    return _as_task_response(task, debug=debug)


@router.get("/models", response_model=ModelListResponse)
async def list_upstream_models(
    prefer_multimodal: bool = Query(default=False),
    x_api_key: str | None = Header(default=None, alias="X-Api-Key"),
) -> ModelListResponse:
    request_model_api_key = (x_api_key or "").strip() or None
    if request_model_api_key is None:
        _raise_bad_request("MISSING_MODEL_API_KEY", "Header X-Api-Key is required")
    try:
        models = model_client.list_models(api_key=request_model_api_key)
        selected = model_client.select_free_model_with_preference(
            api_key=request_model_api_key,
            prefer_multimodal=prefer_multimodal,
        )
    except ModelClientError as exc:
        raise HTTPException(
            status_code=502,
            detail={
                "error_code": "MODEL_LIST_FAILED",
                "error_message": str(exc),
            },
        ) from exc

    model_ids = [str(item.get("id")) for item in models if item.get("id")]
    return ModelListResponse(
        base_url=get_settings().model_base_url,
        selected_free_model=selected,
        models=model_ids,
    )


@router.get("/configs", response_model=ConfigListResponse)
async def list_configs() -> ConfigListResponse:
    names = config_manager.list_names()
    return ConfigListResponse(loaded_count=len(names), configs=names)


@router.get("/configs/{config_name}", response_model=ConfigDetailResponse)
async def get_config(config_name: str) -> ConfigDetailResponse:
    dumped = config_manager.dump_config(config_name)
    if dumped is None:
        raise HTTPException(
            status_code=404,
            detail={
                "error_code": "CONFIG_NOT_FOUND",
                "error_message": f"Config not found: {config_name}",
            },
        )
    return ConfigDetailResponse(name=config_name, config=dumped)


@router.put("/configs/{config_name}", response_model=ConfigUpsertResponse)
async def upsert_config(
    config_name: str,
    config: dict[str, Any] = Body(...),
) -> ConfigUpsertResponse:
    try:
        saved = config_manager.upsert(config_name=config_name, config_dict=config)
    except ConfigLoadError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_CONFIG",
                "error_message": str(exc),
            },
        ) from exc
    return ConfigUpsertResponse(
        name=config_name,
        message="Config upserted",
        config=saved.model_dump(by_alias=True, exclude_none=True),
    )


@router.delete("/configs/{config_name}", response_model=ConfigDeleteResponse)
async def delete_config(config_name: str) -> ConfigDeleteResponse:
    try:
        deleted = config_manager.delete(config_name)
    except ConfigLoadError as exc:
        raise HTTPException(
            status_code=400,
            detail={
                "error_code": "INVALID_CONFIG",
                "error_message": str(exc),
            },
        ) from exc
    if not deleted:
        raise HTTPException(
            status_code=404,
            detail={
                "error_code": "CONFIG_NOT_FOUND",
                "error_message": f"Config not found: {config_name}",
            },
        )
    return ConfigDeleteResponse(name=config_name, message="Config deleted")
