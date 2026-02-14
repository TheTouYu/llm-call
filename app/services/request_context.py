from __future__ import annotations

from contextvars import ContextVar, Token


_trace_id_var: ContextVar[str | None] = ContextVar("trace_id", default=None)
_task_id_var: ContextVar[str | None] = ContextVar("task_id", default=None)


def set_trace_id(trace_id: str | None) -> Token[str | None]:
    return _trace_id_var.set(trace_id)


def reset_trace_id(token: Token[str | None]) -> None:
    _trace_id_var.reset(token)


def get_trace_id() -> str | None:
    return _trace_id_var.get()


def set_task_id(task_id: str | None) -> Token[str | None]:
    return _task_id_var.set(task_id)


def reset_task_id(token: Token[str | None]) -> None:
    _task_id_var.reset(token)


def get_task_id() -> str | None:
    return _task_id_var.get()
