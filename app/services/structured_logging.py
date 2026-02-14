from __future__ import annotations

from datetime import datetime, timezone
import json
import logging
import re
from typing import Any

from app.services.request_context import get_task_id, get_trace_id


_SENSITIVE_KEYS = {
    "authorization",
    "proxy-authorization",
    "apikey",
    "api_key",
    "x-api-key",
}
_APIKEY_PATTERN = re.compile(r"sk-[A-Za-z0-9]{10,}")
_MASK = "***"
_CONFIGURED = False


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _mask_text(value: str) -> str:
    return _APIKEY_PATTERN.sub(_MASK, value)


def redact_payload(node: Any) -> Any:
    if isinstance(node, dict):
        redacted: dict[str, Any] = {}
        for key, value in node.items():
            lowered = key.lower()
            if lowered in _SENSITIVE_KEYS:
                redacted[key] = _MASK
            else:
                redacted[key] = redact_payload(value)
        return redacted
    if isinstance(node, list):
        return [redact_payload(item) for item in node]
    if isinstance(node, str):
        return _mask_text(node)
    return node


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": _utc_now_iso(),
            "level": record.levelname.lower(),
            "logger": record.name,
        }
        if isinstance(record.msg, dict):
            payload.update(redact_payload(record.msg))
        else:
            payload["message"] = _mask_text(record.getMessage())

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def configure_logging(log_level: str = "INFO", force: bool = False) -> None:
    global _CONFIGURED
    if _CONFIGURED and not force:
        return

    level = getattr(logging, log_level.upper(), logging.INFO)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter())

    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)
    root.addHandler(handler)

    # Ensure application loggers always inherit root JSON handler.
    for name in ("app", "app.request", "app.task", "app.model"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.setLevel(level)
        logger.propagate = True
        logger.disabled = False
    _CONFIGURED = True


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    payload: dict[str, Any] = {"event": event, **fields}
    if "trace_id" not in payload:
        trace_id = get_trace_id()
        if trace_id:
            payload["trace_id"] = trace_id
    if "task_id" not in payload:
        task_id = get_task_id()
        if task_id:
            payload["task_id"] = task_id
    logger.info(payload)
