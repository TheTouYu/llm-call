from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Literal, Protocol
from uuid import uuid4

from app.config import get_settings
from app.db.migrations import run_migrations
from app.db.models import TaskORM
from app.db.repository import TaskRepository
from app.db.session import DatabaseSessionManager


TaskStatus = Literal["pending", "processing", "success", "failed"]


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dt_to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc).isoformat()
    return dt.isoformat()


@dataclass
class TaskRecord:
    task_id: str
    file_name: str
    config_name: str | None
    status: TaskStatus
    created_at: str
    updated_at: str
    result: dict[str, Any] | None = None
    raw_output: str | None = None
    usage: dict[str, int] | None = None
    subtask_details: list[dict[str, Any]] | None = None
    error: str | None = None
    cost_ms: int | None = None


class TaskStore(Protocol):
    def create_task(self, file_name: str, config_name: str | None) -> TaskRecord: ...

    def set_status(self, task_id: str, status: TaskStatus) -> TaskRecord | None: ...

    def finish_success(
        self,
        task_id: str,
        result: dict[str, Any],
        cost_ms: int,
        raw_output: str | None = None,
        usage: dict[str, int] | None = None,
        subtask_details: list[dict[str, Any]] | None = None,
    ) -> TaskRecord | None: ...

    def finish_failed(self, task_id: str, error: str, cost_ms: int) -> TaskRecord | None: ...

    def get(self, task_id: str) -> TaskRecord | None: ...

    def clear(self) -> None: ...


class InMemoryTaskStore:
    def __init__(self) -> None:
        self._tasks: dict[str, TaskRecord] = {}
        self._lock = Lock()

    def create_task(self, file_name: str, config_name: str | None) -> TaskRecord:
        task_id = str(uuid4())
        now = _utc_now_iso()
        record = TaskRecord(
            task_id=task_id,
            file_name=file_name,
            config_name=config_name,
            status="pending",
            created_at=now,
            updated_at=now,
        )
        with self._lock:
            self._tasks[task_id] = record
        return record

    def set_status(self, task_id: str, status: TaskStatus) -> TaskRecord | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            task.status = status
            task.updated_at = _utc_now_iso()
            return task

    def finish_success(
        self,
        task_id: str,
        result: dict[str, Any],
        cost_ms: int,
        raw_output: str | None = None,
        usage: dict[str, int] | None = None,
        subtask_details: list[dict[str, Any]] | None = None,
    ) -> TaskRecord | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            task.status = "success"
            task.result = result
            task.raw_output = raw_output
            task.usage = usage
            task.subtask_details = subtask_details
            task.error = None
            task.cost_ms = cost_ms
            task.updated_at = _utc_now_iso()
            return task

    def finish_failed(self, task_id: str, error: str, cost_ms: int) -> TaskRecord | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return None
            task.status = "failed"
            task.error = error
            task.cost_ms = cost_ms
            task.updated_at = _utc_now_iso()
            return task

    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self._tasks.get(task_id)

    def clear(self) -> None:
        with self._lock:
            self._tasks.clear()


class SQLTaskStore:
    def __init__(self, database_url: str) -> None:
        self._db = DatabaseSessionManager(database_url)
        self._repo = TaskRepository(self._db)

    def initialize(self) -> None:
        run_migrations(self._db.database_url)

    def create_task(self, file_name: str, config_name: str | None) -> TaskRecord:
        task_id = str(uuid4())
        record = self._repo.create_task(task_id=task_id, file_name=file_name, config_name=config_name)
        return _orm_to_record(record)

    def set_status(self, task_id: str, status: TaskStatus) -> TaskRecord | None:
        record = self._repo.set_status(task_id=task_id, status=status)
        return _orm_to_record(record) if record else None

    def finish_success(
        self,
        task_id: str,
        result: dict[str, Any],
        cost_ms: int,
        raw_output: str | None = None,
        usage: dict[str, int] | None = None,
        subtask_details: list[dict[str, Any]] | None = None,
    ) -> TaskRecord | None:
        record = self._repo.finish_success(
            task_id=task_id,
            result=result,
            cost_ms=cost_ms,
            raw_output=raw_output,
            usage=usage,
            subtask_details=subtask_details,
        )
        return _orm_to_record(record) if record else None

    def finish_failed(self, task_id: str, error: str, cost_ms: int) -> TaskRecord | None:
        record = self._repo.finish_failed(task_id=task_id, error=error, cost_ms=cost_ms)
        return _orm_to_record(record) if record else None

    def get(self, task_id: str) -> TaskRecord | None:
        record = self._repo.get(task_id)
        return _orm_to_record(record) if record else None

    def clear(self) -> None:
        self._repo.clear()


def _orm_to_record(record: TaskORM) -> TaskRecord:
    return TaskRecord(
        task_id=record.id,
        file_name=record.file_name,
        config_name=record.config_name,
        status=record.status,  # type: ignore[assignment]
        created_at=_dt_to_iso(record.created_at),
        updated_at=_dt_to_iso(record.updated_at),
        result=record.result,
        raw_output=record.raw_output,
        usage=record.usage,
        subtask_details=record.subtask_details,
        error=record.error,
        cost_ms=record.cost_ms,
    )


def _build_task_store() -> TaskStore:
    settings = get_settings()
    backend = settings.task_store_backend.strip().lower()
    if backend == "sqlite":
        return SQLTaskStore(database_url=settings.task_store_db_url)
    return InMemoryTaskStore()


task_store: TaskStore = _build_task_store()


def initialize_task_store() -> None:
    if isinstance(task_store, SQLTaskStore):
        task_store.initialize()
