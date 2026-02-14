from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete

from app.db.models import TaskORM
from app.db.session import DatabaseSessionManager


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TaskRepository:
    def __init__(self, db: DatabaseSessionManager) -> None:
        self._db = db

    def create_task(self, task_id: str, file_name: str, config_name: str | None) -> TaskORM:
        now = _utc_now()
        record = TaskORM(
            id=task_id,
            file_name=file_name,
            config_name=config_name,
            status="pending",
            created_at=now,
            updated_at=now,
        )
        with self._db.session() as session:
            session.add(record)
            session.commit()
            session.refresh(record)
            return record

    def get(self, task_id: str) -> TaskORM | None:
        with self._db.session() as session:
            return session.get(TaskORM, task_id)

    def set_status(self, task_id: str, status: str) -> TaskORM | None:
        with self._db.session() as session:
            task = session.get(TaskORM, task_id)
            if not task:
                return None
            task.status = status
            task.updated_at = _utc_now()
            session.commit()
            session.refresh(task)
            return task

    def finish_success(
        self,
        task_id: str,
        result: dict[str, Any],
        cost_ms: int,
        raw_output: str | None = None,
        usage: dict[str, int] | None = None,
        subtask_details: list[dict[str, Any]] | None = None,
    ) -> TaskORM | None:
        with self._db.session() as session:
            task = session.get(TaskORM, task_id)
            if not task:
                return None
            task.status = "success"
            task.result = result
            task.raw_output = raw_output
            task.usage = usage
            task.subtask_details = subtask_details
            task.error = None
            task.cost_ms = cost_ms
            task.updated_at = _utc_now()
            session.commit()
            session.refresh(task)
            return task

    def finish_failed(self, task_id: str, error: str, cost_ms: int) -> TaskORM | None:
        with self._db.session() as session:
            task = session.get(TaskORM, task_id)
            if not task:
                return None
            task.status = "failed"
            task.error = error
            task.cost_ms = cost_ms
            task.updated_at = _utc_now()
            session.commit()
            session.refresh(task)
            return task

    def clear(self) -> None:
        with self._db.session() as session:
            session.execute(delete(TaskORM))
            session.commit()
