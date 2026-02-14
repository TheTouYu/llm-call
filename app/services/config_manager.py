from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from threading import Event, RLock, Thread
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from watchfiles import watch

from app.config import get_settings


_ENV_VAR_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


class ConfigLoadError(Exception):
    """Raised when config files fail to load or validate."""


class RouteRule(BaseModel):
    pages: list[int | str]
    config: str
    output_key: str | None = None


class FinalLLMStructuring(BaseModel):
    enabled: bool = False
    model: str | None = None
    prompt: str | None = None
    on_failure: Literal["fail_task", "fallback_raw"] = "fail_task"


class ModelArgs(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    url: str | None = None
    apikey: str | None = None
    model: str
    use_system_prompt_content: str | None = None
    use_prompt_content: bool = False
    prompt: str | None = None
    temperature: float = 0.0
    max_tokens: int | None = None
    use_pdf_pages: list[int | str] | None = None
    use_pdf_mode: Literal["merge", "route"] = "merge"
    route_rules: list[RouteRule] | None = None
    final_llm_structuring: FinalLLMStructuring | None = None
    type_: str | None = Field(default=None, alias="_type")


class ModelConfig(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    args: ModelArgs = Field(alias="_args")
    response_format: dict[str, Any] | None = None


@dataclass(frozen=True)
class ConfigSnapshot:
    loaded_count: int
    names: list[str]
    last_error: str | None


@dataclass(frozen=True)
class ConfigSource:
    file_path: Path
    root_kind: Literal["single", "mapping"]


class ConfigManager:
    def __init__(self, config_dir: Path) -> None:
        self.config_dir = config_dir
        self._configs: dict[str, ModelConfig] = {}
        self._config_sources: dict[str, ConfigSource] = {}
        self._lock = RLock()
        self._stop_event = Event()
        self._watch_thread: Thread | None = None
        self._last_error: str | None = None

    def load_all(self) -> None:
        loaded: dict[str, ModelConfig] = {}
        sources: dict[str, ConfigSource] = {}
        if not self.config_dir.exists():
            with self._lock:
                self._configs = {}
                self._config_sources = {}
                self._last_error = None
            return

        for file_path in sorted(self.config_dir.rglob("*.json")):
            raw = self._read_json(file_path)
            entries, root_kind = self._extract_entries(file_path, raw)
            for name, config_dict in entries.items():
                if name in loaded:
                    raise ConfigLoadError(f"Duplicate config name: {name}")
                try:
                    loaded[name] = ModelConfig.model_validate(self._expand_env_vars(config_dict))
                except ValidationError as exc:
                    raise ConfigLoadError(f"Invalid config '{name}' in {file_path}: {exc}") from exc
                sources[name] = ConfigSource(file_path=file_path, root_kind=root_kind)

        self._validate_route_refs(loaded)
        self._validate_no_cycles(loaded)
        self._validate_final_structuring(loaded)
        with self._lock:
            self._configs = loaded
            self._config_sources = sources
            self._last_error = None

    def get(self, config_name: str) -> ModelConfig | None:
        with self._lock:
            return self._configs.get(config_name)

    def list_names(self) -> list[str]:
        with self._lock:
            return sorted(self._configs.keys())

    def upsert(self, config_name: str, config_dict: dict[str, Any]) -> ModelConfig:
        if not config_name.strip():
            raise ConfigLoadError("config_name cannot be empty")
        validated = self._validate_model_config(config_name=config_name, config_dict=config_dict)
        with self._lock:
            simulated = dict(self._configs)
            simulated[config_name] = validated
            self._validate_route_refs(simulated)
            self._validate_no_cycles(simulated)
            self._validate_final_structuring(simulated)
            source = self._config_sources.get(config_name)

        if source and source.root_kind == "mapping":
            target_raw = self._read_json(source.file_path)
            target_raw[config_name] = config_dict
            self._write_json(source.file_path, target_raw)
        else:
            target_dir = self.config_dir / "managed"
            target_dir.mkdir(parents=True, exist_ok=True)
            target_file = source.file_path if source else target_dir / f"{config_name}.json"
            self._write_json(target_file, config_dict)

        self.load_all()
        config = self.get(config_name)
        if not config:
            raise ConfigLoadError(f"Failed to load config after upsert: {config_name}")
        return config

    def delete(self, config_name: str) -> bool:
        with self._lock:
            source = self._config_sources.get(config_name)
            if not source:
                return False
            simulated = dict(self._configs)
            simulated.pop(config_name, None)
            self._validate_route_refs(simulated)
            self._validate_no_cycles(simulated)
            self._validate_final_structuring(simulated)

        if source.root_kind == "mapping":
            target_raw = self._read_json(source.file_path)
            target_raw.pop(config_name, None)
            self._write_json(source.file_path, target_raw)
        else:
            if source.file_path.exists():
                source.file_path.unlink()

        self.load_all()
        return True

    def dump_config(self, config_name: str) -> dict[str, Any] | None:
        config = self.get(config_name)
        if not config:
            return None
        return config.model_dump(by_alias=True, exclude_none=True)

    def resolve_name(self, file_name: str, requested_name: str | None) -> str:
        if requested_name:
            if not self.get(requested_name):
                raise ConfigLoadError(f"Config not found: {requested_name}")
            return requested_name

        settings = get_settings()
        extension = Path(file_name).suffix.lower()
        if extension == ".pdf":
            resolved = settings.default_pdf_config_name
        else:
            resolved = settings.default_image_config_name

        if not self.get(resolved):
            raise ConfigLoadError(f"Default config not found: {resolved}")
        return resolved

    def start_hot_reload(self) -> None:
        if self._watch_thread and self._watch_thread.is_alive():
            return
        self._stop_event.clear()
        self._watch_thread = Thread(target=self._watch_loop, daemon=True)
        self._watch_thread.start()

    def stop_hot_reload(self) -> None:
        self._stop_event.set()
        if self._watch_thread:
            self._watch_thread.join(timeout=2)

    def snapshot(self) -> ConfigSnapshot:
        with self._lock:
            return ConfigSnapshot(
                loaded_count=len(self._configs),
                names=sorted(self._configs.keys()),
                last_error=self._last_error,
            )

    def _watch_loop(self) -> None:
        self.config_dir.mkdir(parents=True, exist_ok=True)
        for changes in watch(str(self.config_dir), recursive=True, stop_event=self._stop_event):
            if not any(path.endswith(".json") for _, path in changes):
                continue
            try:
                self.load_all()
            except ConfigLoadError as exc:
                with self._lock:
                    self._last_error = str(exc)

    @staticmethod
    def _read_json(file_path: Path) -> dict[str, Any]:
        try:
            parsed = json.loads(file_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigLoadError(f"Invalid JSON in {file_path}: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ConfigLoadError(f"JSON root must be an object in {file_path}")
        return parsed

    @staticmethod
    def _extract_entries(file_path: Path, raw: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], Literal["single", "mapping"]]:
        if "_args" in raw:
            return {file_path.stem: raw}, "single"
        extracted: dict[str, dict[str, Any]] = {}
        for key, value in raw.items():
            if not isinstance(value, dict):
                raise ConfigLoadError(f"Config '{key}' in {file_path} must be an object")
            extracted[key] = value
        return extracted, "mapping"

    @staticmethod
    def _write_json(file_path: Path, content: dict[str, Any]) -> None:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = file_path.with_suffix(f"{file_path.suffix}.tmp")
        tmp_path.write_text(
            json.dumps(content, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(file_path)

    @classmethod
    def _validate_model_config(cls, config_name: str, config_dict: dict[str, Any]) -> ModelConfig:
        try:
            return ModelConfig.model_validate(cls._expand_env_vars(config_dict))
        except ValidationError as exc:
            raise ConfigLoadError(f"Invalid config '{config_name}': {exc}") from exc

    @classmethod
    def _expand_env_vars(cls, node: Any) -> Any:
        if isinstance(node, dict):
            return {key: cls._expand_env_vars(value) for key, value in node.items()}
        if isinstance(node, list):
            return [cls._expand_env_vars(value) for value in node]
        if isinstance(node, str):
            return cls._replace_env(node)
        return node

    @staticmethod
    def _replace_env(value: str) -> str:
        def _sub(match: re.Match[str]) -> str:
            env_key = match.group(1)
            return os.getenv(env_key, "")

        return _ENV_VAR_PATTERN.sub(_sub, value)

    @staticmethod
    def _validate_route_refs(configs: dict[str, ModelConfig]) -> None:
        names = set(configs.keys())
        for config_name, config in configs.items():
            if not config.args.route_rules:
                continue
            for rule in config.args.route_rules:
                if rule.config not in names:
                    raise ConfigLoadError(
                        f"Config '{config_name}' route_rules references missing config '{rule.config}'",
                    )

    @staticmethod
    def _validate_no_cycles(configs: dict[str, ModelConfig]) -> None:
        graph: dict[str, list[str]] = {}
        for config_name, config in configs.items():
            refs = []
            if config.args.route_rules:
                refs = [rule.config for rule in config.args.route_rules]
            graph[config_name] = refs

        visiting: set[str] = set()
        visited: set[str] = set()

        def _dfs(node: str, stack: list[str]) -> None:
            if node in visiting:
                cycle = " -> ".join(stack + [node])
                raise ConfigLoadError(f"Detected config cycle: {cycle}")
            if node in visited:
                return
            visiting.add(node)
            for nxt in graph[node]:
                _dfs(nxt, stack + [node])
            visiting.remove(node)
            visited.add(node)

        for name in graph:
            _dfs(name, [])

    @staticmethod
    def _validate_final_structuring(configs: dict[str, ModelConfig]) -> None:
        for config_name, config in configs.items():
            setting = config.args.final_llm_structuring
            if not setting or not setting.enabled:
                continue
            if not setting.model or not setting.model.strip():
                raise ConfigLoadError(
                    f"Config '{config_name}' final_llm_structuring.model is required when enabled=true",
                )
            if config.response_format is None:
                raise ConfigLoadError(
                    f"Config '{config_name}' requires response_format when final_llm_structuring.enabled=true",
                )


config_manager = ConfigManager(Path(get_settings().config_dir))
