from contextlib import asynccontextmanager
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from app.api.system import router as system_router
from app.api.tasks import router as tasks_router
from app.config import get_settings
from app.services.config_manager import ConfigLoadError, config_manager
from app.services.file_storage import temp_file_manager
from app.services.request_context import reset_task_id, reset_trace_id, set_task_id, set_trace_id
from app.services.security import api_rate_limiter
from app.services.structured_logging import configure_logging, get_logger, log_event
from app.services.task_store import initialize_task_store


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level)
    logger = get_logger("app.request")

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        # Uvicorn may apply its own logging config; force-reset app JSON logging at runtime startup.
        configure_logging(get_settings().log_level, force=True)
        temp_file_manager.cleanup_stale_files()
        initialize_task_store()
        configure_logging(get_settings().log_level, force=True)
        log_event(logger, "app.startup.logging_ready", log_level=get_settings().log_level)
        try:
            config_manager.load_all()
        except ConfigLoadError:
            # Keep service alive; detailed failure can be checked via /info.
            pass
        config_manager.start_hot_reload()
        yield
        config_manager.stop_hot_reload()

    app = FastAPI(
        title="大模型调用-接收器",
        description="配置驱动的文档智能处理服务",
        version=settings.service_version,
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def trace_logging_middleware(request: Request, call_next) -> Response:
        current_settings = get_settings()
        trace_id = request.headers.get("x-trace-id") or str(uuid4())
        trace_token = set_trace_id(trace_id)
        task_token = set_task_id(None)
        start_at = time.perf_counter()
        status_code = 500
        try:
            if request.url.path.startswith("/api/v1"):
                if current_settings.api_key_enabled:
                    received_api_key = request.headers.get("x-api-key")
                    if (not current_settings.api_key_value) or received_api_key != current_settings.api_key_value:
                        status_code = 401
                        return JSONResponse(
                            status_code=401,
                            content={
                                "detail": {
                                    "error_code": "UNAUTHORIZED",
                                    "error_message": "Invalid API key",
                                },
                            },
                        )
                if (
                    request.url.path.startswith("/api/v1/configs")
                    and request.method in {"PUT", "DELETE"}
                    and current_settings.config_admin_key
                ):
                    config_admin_key = request.headers.get("x-config-admin-key")
                    if config_admin_key != current_settings.config_admin_key:
                        status_code = 403
                        return JSONResponse(
                            status_code=403,
                            content={
                                "detail": {
                                    "error_code": "CONFIG_ADMIN_FORBIDDEN",
                                    "error_message": "Invalid config admin key",
                                },
                            },
                        )
                client_ip = request.headers.get("x-forwarded-for", "")
                if "," in client_ip:
                    client_ip = client_ip.split(",", 1)[0].strip()
                if not client_ip:
                    client_ip = request.client.host if request.client else "unknown"
                if (
                    current_settings.api_rate_limit_per_minute > 0
                    and not api_rate_limiter.allow(client_ip, current_settings.api_rate_limit_per_minute)
                ):
                    status_code = 429
                    return JSONResponse(
                        status_code=429,
                        content={
                            "detail": {
                                "error_code": "RATE_LIMITED",
                                "error_message": "Rate limit exceeded",
                            },
                        },
                    )
            response = await call_next(request)
            status_code = response.status_code
            response.headers["X-Trace-Id"] = trace_id
            return response
        finally:
            duration_ms = int((time.perf_counter() - start_at) * 1000)
            log_event(
                logger,
                "request.completed",
                method=request.method,
                path=request.url.path,
                query=str(request.query_params),
                status_code=status_code,
                duration_ms=duration_ms,
                request_headers=dict(request.headers),
            )
            reset_task_id(task_token)
            reset_trace_id(trace_token)

    app.include_router(system_router)
    app.include_router(tasks_router)
    return app


app = create_app()
