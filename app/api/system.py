from datetime import datetime, timezone

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from app.config import get_settings
from app.services.config_manager import config_manager
from app.services.metrics import export_metrics


router = APIRouter(tags=["system"])


class HealthResponse(BaseModel):
    status: str
    service: str
    version: str
    timestamp: str


class InfoResponse(BaseModel):
    service: str
    version: str
    environment: str
    api_version: str
    supported_endpoints: list[str]
    loaded_configs: list[str]
    config_last_error: str | None
    timestamp: str


def _now_iso_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


@router.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    settings = get_settings()
    return HealthResponse(
        status="ok",
        service=settings.service_name,
        version=settings.service_version,
        timestamp=_now_iso_utc(),
    )


@router.get("/info", response_model=InfoResponse)
async def info() -> InfoResponse:
    settings = get_settings()
    snapshot = config_manager.snapshot()
    return InfoResponse(
        service=settings.service_name,
        version=settings.service_version,
        environment=settings.environment,
        api_version=settings.api_version,
        supported_endpoints=[
            "/health",
            "/info",
            "/metrics",
            "/api/v1/process",
            "/api/v1/tasks/{task_id}",
            "/api/v1/models",
            "/api/v1/configs",
            "/api/v1/configs/{config_name}",
        ],
        loaded_configs=snapshot.names,
        config_last_error=snapshot.last_error,
        timestamp=_now_iso_utc(),
    )


@router.get("/metrics", response_class=PlainTextResponse)
async def metrics() -> PlainTextResponse:
    return PlainTextResponse(content=export_metrics().decode("utf-8"))
