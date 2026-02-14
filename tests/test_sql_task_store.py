from pathlib import Path

from app.services.task_store import SQLTaskStore


def test_sql_task_store_roundtrip(tmp_path: Path) -> None:
    db_path = tmp_path / "tasks.db"
    store = SQLTaskStore(f"sqlite:///{db_path}")
    store.initialize()

    created = store.create_task(file_name="a.pdf", config_name="demo")
    assert created.task_id
    assert created.status == "pending"

    processing = store.set_status(created.task_id, "processing")
    assert processing is not None
    assert processing.status == "processing"

    success = store.finish_success(
        task_id=created.task_id,
        result={"ok": True},
        cost_ms=12,
        raw_output='{"ok": true}',
        usage={"prompt_tokens": 1, "completion_tokens": 2},
        subtask_details=[{"status": "success"}],
    )
    assert success is not None
    assert success.status == "success"
    assert success.result == {"ok": True}
    assert success.usage == {"prompt_tokens": 1, "completion_tokens": 2}

    fetched = store.get(created.task_id)
    assert fetched is not None
    assert fetched.status == "success"
    assert fetched.subtask_details == [{"status": "success"}]

    store.clear()
    assert store.get(created.task_id) is None
