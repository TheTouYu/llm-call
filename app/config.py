from dataclasses import dataclass
import os


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class AppSettings:
    service_name: str
    service_version: str
    environment: str
    api_version: str
    max_file_size_mb: int
    config_dir: str
    upload_temp_dir: str
    default_image_config_name: str
    default_pdf_config_name: str
    model_base_url: str
    model_api_key: str | None
    model_prefer_free: bool
    model_timeout_seconds: float
    model_retry_attempts: int
    model_retry_backoff_seconds: float
    model_circuit_breaker_threshold: int
    model_circuit_breaker_reset_seconds: int
    model_max_concurrent_requests: int
    task_store_backend: str
    task_store_db_url: str
    log_level: str
    api_key_enabled: bool
    api_key_value: str | None
    api_rate_limit_per_minute: int
    config_admin_key: str | None
    model_domain_whitelist: tuple[str, ...]

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024


def get_settings() -> AppSettings:
    return AppSettings(
        service_name=os.getenv("APP_SERVICE_NAME", "llm-call"),
        service_version=os.getenv("APP_VERSION", "0.1.0"),
        environment=os.getenv("APP_ENV", "dev"),
        api_version="v1",
        max_file_size_mb=int(os.getenv("APP_MAX_FILE_SIZE_MB", "20")),
        config_dir=os.getenv("APP_CONFIG_DIR", "configs"),
        upload_temp_dir=os.getenv("APP_UPLOAD_TEMP_DIR", "tmp/uploads"),
        default_image_config_name=os.getenv("APP_DEFAULT_IMAGE_CONFIG", "ocr_full_page"),
        default_pdf_config_name=os.getenv("APP_DEFAULT_PDF_CONFIG", "General_Order"),
        model_base_url=os.getenv("APP_MODEL_BASE_URL", "http://localhost:3000"),
        model_api_key=os.getenv("APP_MODEL_API_KEY"),
        model_prefer_free=_env_bool("APP_MODEL_PREFER_FREE", True),
        model_timeout_seconds=float(os.getenv("APP_MODEL_TIMEOUT_SECONDS", "60")),
        model_retry_attempts=int(os.getenv("APP_MODEL_RETRY_ATTEMPTS", "2")),
        model_retry_backoff_seconds=float(os.getenv("APP_MODEL_RETRY_BACKOFF_SECONDS", "0.6")),
        model_circuit_breaker_threshold=int(os.getenv("APP_MODEL_CIRCUIT_BREAKER_THRESHOLD", "3")),
        model_circuit_breaker_reset_seconds=int(os.getenv("APP_MODEL_CIRCUIT_BREAKER_RESET_SECONDS", "30")),
        model_max_concurrent_requests=int(os.getenv("APP_MODEL_MAX_CONCURRENT_REQUESTS", "5")),
        task_store_backend=os.getenv("APP_TASK_STORE_BACKEND", "memory"),
        task_store_db_url=os.getenv("APP_TASK_STORE_DB_URL", "sqlite:///tmp/llm_call_tasks.db"),
        log_level=os.getenv("APP_LOG_LEVEL", "INFO"),
        api_key_enabled=_env_bool("APP_API_KEY_ENABLED", False),
        api_key_value=os.getenv("APP_API_KEY_VALUE"),
        api_rate_limit_per_minute=int(os.getenv("APP_API_RATE_LIMIT_PER_MINUTE", "0")),
        config_admin_key=os.getenv("APP_CONFIG_ADMIN_KEY"),
        model_domain_whitelist=tuple(
            item.strip().lower()
            for item in os.getenv("APP_MODEL_DOMAIN_WHITELIST", "").split(",")
            if item.strip()
        ),
    )
