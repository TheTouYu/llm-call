from typing import Any, Literal

from pydantic import BaseModel


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int


class ProcessSuccessResponse(BaseModel):
    task_id: str
    status: Literal["success"]
    result: dict[str, Any]
    raw_output: str | None = None
    usage: Usage | None = None
    subtask_details: list[dict[str, Any]] | None = None
    cost_ms: int


class ProcessSuccessCompactResponse(BaseModel):
    task_id: str
    status: Literal["success"]
    result: dict[str, Any]
    cost_ms: int


class ProcessAsyncAcceptedResponse(BaseModel):
    task_id: str
    status: Literal["processing"]
    message: str


class TaskQueryResponse(BaseModel):
    task_id: str
    status: Literal["pending", "processing", "success", "failed"]
    config_name: str | None
    file_name: str
    result: dict[str, Any] | None = None
    raw_output: str | None = None
    usage: Usage | None = None
    subtask_details: list[dict[str, Any]] | None = None
    error: str | None = None
    cost_ms: int | None = None
    created_at: str
    updated_at: str


class TaskQueryCompactResponse(BaseModel):
    task_id: str
    status: Literal["pending", "processing", "success", "failed"]
    config_name: str | None
    file_name: str
    result: dict[str, Any] | None = None
    error: str | None = None
    cost_ms: int | None = None
    created_at: str
    updated_at: str


class ModelListResponse(BaseModel):
    base_url: str
    selected_free_model: str
    models: list[str]


class ConfigListResponse(BaseModel):
    loaded_count: int
    configs: list[str]


class ConfigDetailResponse(BaseModel):
    name: str
    config: dict[str, Any]


class ConfigUpsertResponse(BaseModel):
    name: str
    message: str
    config: dict[str, Any]


class ConfigDeleteResponse(BaseModel):
    name: str
    message: str
