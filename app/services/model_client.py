from __future__ import annotations

from dataclasses import dataclass
import base64
import json
import threading
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from app.config import get_settings
from app.services.config_manager import ModelConfig
from app.services.structured_logging import get_logger, log_event


class ModelClientError(Exception):
    """Raised when model invocation fails."""


class ModelCircuitOpenError(ModelClientError):
    """Raised when circuit breaker is open."""


class RetryableModelError(ModelClientError):
    """Raised when request can be retried."""


@dataclass
class _CircuitState:
    failures: int = 0
    opened_until_ts: float | None = None


@dataclass(frozen=True)
class ModelCallResult:
    model: str
    content: str
    raw_output: str
    usage: dict[str, int] | None


class ModelClient:
    def __init__(self) -> None:
        settings = get_settings()
        self._base_url = settings.model_base_url.rstrip("/")
        self._timeout_seconds = settings.model_timeout_seconds
        self._retry_attempts = settings.model_retry_attempts
        self._retry_backoff = settings.model_retry_backoff_seconds
        self._prefer_free = settings.model_prefer_free
        self._breaker_threshold = settings.model_circuit_breaker_threshold
        self._breaker_reset_seconds = settings.model_circuit_breaker_reset_seconds
        self._default_api_key = settings.model_api_key
        self._domain_whitelist = set(settings.model_domain_whitelist)
        self._client = httpx.Client(timeout=self._timeout_seconds)
        self._state_lock = threading.Lock()
        self._circuit_state = _CircuitState()
        self._semaphore = threading.BoundedSemaphore(settings.model_max_concurrent_requests)
        self._free_model_cache: tuple[str, float] | None = None
        self._free_model_ttl_seconds = 300.0
        self._logger = get_logger("app.model")

    def list_models(self, api_key: str | None = None) -> list[dict[str, Any]]:
        key = self._resolve_api_key(api_key)
        payload = self._request_json("GET", "/v1/models", key, body=None)
        models = payload.get("data")
        if not isinstance(models, list):
            raise ModelClientError("Unexpected /v1/models response")
        return [m for m in models if isinstance(m, dict)]

    def select_free_model(self, api_key: str | None = None) -> str:
        return self.select_free_model_with_preference(api_key=api_key, prefer_multimodal=False)

    def select_free_model_with_preference(
        self,
        api_key: str | None = None,
        prefer_multimodal: bool = False,
    ) -> str:
        with self._state_lock:
            if self._free_model_cache and (time.time() - self._free_model_cache[1] < self._free_model_ttl_seconds):
                cached = self._free_model_cache[0]
                if (not prefer_multimodal) or self._is_multimodal_model_id(cached):
                    return cached

        key = self._resolve_api_key(api_key)
        free_ids = self.list_free_models(key)
        if prefer_multimodal:
            multimodal = [model_id for model_id in free_ids if self._is_multimodal_model_id(model_id)]
            if multimodal:
                free_ids = multimodal
        if not free_ids:
            raise ModelClientError("No free model available from /v1/models")

        free_ids.sort(key=self._free_model_sort_key)
        selected = free_ids[0]
        with self._state_lock:
            self._free_model_cache = (selected, time.time())
        return selected

    def list_free_models(self, api_key: str | None = None) -> list[str]:
        key = self._resolve_api_key(api_key)
        models = self.list_models(key)
        ids = [str(item.get("id", "")) for item in models if item.get("id")]
        return [model_id for model_id in ids if "free" in model_id.lower()]

    def invoke_document(
        self,
        config_name: str,
        config: ModelConfig,
        file_name: str,
        temp_file_path: str,
        payload_size: int,
        image_payloads: list[bytes] | None = None,
        enforce_response_format_prompt: bool = True,
    ) -> ModelCallResult:
        api_key = self._resolve_api_key(config.args.apikey)
        candidate_models = [config.args.model]
        allow_free_fallback = bool(getattr(config.args, "prefer_free_fallback", True))
        if self._prefer_free and allow_free_fallback:
            free_models = self.list_free_models(api_key=api_key)
            if image_payloads:
                multimodal_free = [m for m in free_models if self._is_multimodal_model_id(m)]
                free_candidates = multimodal_free if multimodal_free else free_models
            elif free_models:
                free_candidates = free_models
            else:
                free_candidates = []

            if free_candidates:
                ordered = sorted(set(free_candidates), key=self._free_model_sort_key)
                if config.args.model in ordered:
                    ordered.remove(config.args.model)
                candidate_models = [config.args.model, *ordered]

        user_prompt = config.args.prompt or ""
        if not config.args.use_prompt_content:
            user_prompt = (
                "Process uploaded document metadata and return extraction result.\n"
                f"config_name: {config_name}\n"
                f"file_name: {file_name}\n"
                f"temp_file_path: {temp_file_path}\n"
                f"payload_size: {payload_size}\n"
            )
        if enforce_response_format_prompt and config.response_format:
            user_prompt += self._build_response_format_instruction(config.response_format)

        system_prompt = config.args.use_system_prompt_content or "You are an accurate document extraction assistant."
        last_error: Exception | None = None
        has_images = bool(image_payloads)
        response_format_keys = list(config.response_format.keys()) if isinstance(config.response_format, dict) else None
        for model in candidate_models[:10]:
            body: dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": self._build_user_content(user_prompt, image_payloads)},
                ],
                "temperature": config.args.temperature,
            }
            if config.args.max_tokens:
                body["max_tokens"] = config.args.max_tokens

            try:
                log_event(
                    self._logger,
                    "model.invoke.attempt",
                    config_name=config_name,
                    model=model,
                    has_images=has_images,
                    candidate_count=len(candidate_models),
                    prompt_chars=len(user_prompt),
                    response_format_keys=response_format_keys,
                )
                response = self._request_json("POST", "/v1/chat/completions", api_key, body=body)
                result = ModelCallResult(
                    model=model,
                    content=self._extract_text(response),
                    raw_output=json.dumps(response, ensure_ascii=False),
                    usage=self._extract_usage(response.get("usage")),
                )
                log_event(
                    self._logger,
                    "model.invoke.success",
                    config_name=config_name,
                    model=model,
                    has_images=has_images,
                    content_chars=len(result.content),
                    usage=result.usage,
                )
                return result
            except ModelClientError as exc:
                last_error = exc
                log_event(
                    self._logger,
                    "model.invoke.failed",
                    config_name=config_name,
                    model=model,
                    has_images=has_images,
                    error=str(exc),
                )
                continue
        raise ModelClientError(f"Model invocation failed for candidates: {last_error}")

    def _request_json(
        self,
        method: str,
        path: str,
        api_key: str,
        body: dict[str, Any] | None,
    ) -> dict[str, Any]:
        self._assert_base_url_allowed(self._base_url)
        self._check_circuit_open()
        last_error: Exception | None = None

        for attempt in range(self._retry_attempts + 1):
            try:
                with self._semaphore:
                    headers = {"Authorization": f"Bearer {api_key}"}
                    response = self._client.request(
                        method=method,
                        url=f"{self._base_url}{path}",
                        headers=headers,
                        json=body,
                    )
                if response.status_code in {429, 500, 502, 503, 504}:
                    raise RetryableModelError(
                        f"Transient upstream status={response.status_code}, body={response.text}",
                    )
                if response.status_code >= 400:
                    raise ModelClientError(
                        f"Upstream request failed status={response.status_code}, body={response.text}",
                    )

                payload = response.json()
                if not isinstance(payload, dict):
                    raise ModelClientError("Upstream response is not a JSON object")
                self._mark_success()
                return payload
            except RetryableModelError as exc:
                last_error = exc
                if attempt >= self._retry_attempts:
                    self._mark_failure()
                    break
                time.sleep(self._retry_backoff * (2**attempt))
            except httpx.HTTPError as exc:
                last_error = exc
                if attempt >= self._retry_attempts:
                    self._mark_failure()
                    break
                time.sleep(self._retry_backoff * (2**attempt))
            except ModelClientError as exc:
                last_error = exc
                self._mark_failure()
                break

        raise ModelClientError(f"Model request failed after retries: {last_error}")

    def _assert_base_url_allowed(self, base_url: str) -> None:
        if not self._domain_whitelist:
            return
        parsed = urlparse(base_url)
        host = (parsed.hostname or "").lower()
        if not host:
            raise ModelClientError(f"Invalid model base URL: {base_url}")
        if host not in self._domain_whitelist:
            raise ModelClientError(
                f"Blocked model base URL host: {host} not in whitelist",
            )

    def _check_circuit_open(self) -> None:
        with self._state_lock:
            if (
                self._circuit_state.opened_until_ts is not None
                and time.time() < self._circuit_state.opened_until_ts
            ):
                raise ModelCircuitOpenError("Model circuit breaker is open")

    def _mark_success(self) -> None:
        with self._state_lock:
            self._circuit_state.failures = 0
            self._circuit_state.opened_until_ts = None

    def _mark_failure(self) -> None:
        with self._state_lock:
            self._circuit_state.failures += 1
            if self._circuit_state.failures >= self._breaker_threshold:
                self._circuit_state.opened_until_ts = time.time() + self._breaker_reset_seconds

    def _resolve_api_key(self, maybe_key: str | None) -> str:
        token = maybe_key or self._default_api_key
        if not token:
            raise ModelClientError("Missing model API key, set APP_MODEL_API_KEY")
        return token

    @staticmethod
    def _free_model_sort_key(model_id: str) -> tuple[int, int, str]:
        lower = model_id.lower()
        suffix_score = 0 if lower.endswith(":free") or lower.endswith("/free") else 1
        return (suffix_score, len(model_id), lower)

    @staticmethod
    def _is_multimodal_model_id(model_id: str) -> bool:
        lowered = model_id.lower()
        keywords = ("vl", "vision", "omni", "pixtral", "llava", "internvl")
        return any(keyword in lowered for keyword in keywords)

    @classmethod
    def _build_user_content(cls, text_prompt: str, image_payloads: list[bytes] | None) -> str | list[dict[str, Any]]:
        if not image_payloads:
            return text_prompt
        content: list[dict[str, Any]] = [{"type": "text", "text": text_prompt}]
        for image_payload in image_payloads:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": cls._to_data_url(image_payload)},
                },
            )
        return content

    @staticmethod
    def _to_data_url(image_payload: bytes) -> str:
        mime = "image/png"
        if image_payload.startswith(b"\xff\xd8"):
            mime = "image/jpeg"
        elif image_payload.startswith(b"RIFF") and b"WEBP" in image_payload[:16]:
            mime = "image/webp"
        encoded = base64.b64encode(image_payload).decode("ascii")
        return f"data:{mime};base64,{encoded}"

    @staticmethod
    def _extract_text(payload: dict[str, Any]) -> str:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ModelClientError("Missing choices in model response")
        first = choices[0]
        if not isinstance(first, dict):
            raise ModelClientError("Invalid choices[0] format")
        message = first.get("message")
        if not isinstance(message, dict):
            raise ModelClientError("Missing message in model response")
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            text_parts: list[str] = []
            for item in content:
                if isinstance(item, dict) and item.get("type") == "text":
                    text = item.get("text")
                    if isinstance(text, str):
                        text_parts.append(text)
            if text_parts:
                return "\n".join(text_parts)
        raise ModelClientError("Unsupported model message content format")

    @staticmethod
    def _extract_usage(usage: Any) -> dict[str, int] | None:
        if not isinstance(usage, dict):
            return None
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        if isinstance(prompt_tokens, int) and isinstance(completion_tokens, int):
            return {
                "prompt_tokens": prompt_tokens,
                "completion_tokens": completion_tokens,
            }
        return None

    @staticmethod
    def _build_response_format_instruction(response_format: dict[str, Any]) -> str:
        keys = list(response_format.keys())
        null_template = {key: None for key in keys}
        return (
            "\n\nResponse format constraints:\n"
            "- Return exactly one valid JSON object.\n"
            "- Use exactly these keys (no extra/missing keys): "
            f"{', '.join(keys)}\n"
            "- Value type must be string or null.\n"
            "- If a field cannot be determined, set null.\n"
            "- Do not output markdown, code fences, or explanations.\n"
            "JSON template:\n"
            f"{json.dumps(null_template, ensure_ascii=False)}"
        )


model_client = ModelClient()
