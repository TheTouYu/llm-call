from pathlib import Path

from sqlalchemy import inspect, text

from app.db import migrations
from app.db.migrations import run_migrations
from app.db.session import DatabaseSessionManager


def test_run_migrations_creates_tasks_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "migrate.db"
    database_url = f"sqlite:///{db_path}"

    run_migrations(database_url)

    db = DatabaseSessionManager(database_url)
    inspector = inspect(db.engine)

    assert "tasks" in inspector.get_table_names()
    task_columns = {column["name"] for column in inspector.get_columns("tasks")}
    assert task_columns == {
        "id",
        "config_name",
        "file_name",
        "status",
        "result",
        "raw_output",
        "usage",
        "subtask_details",
        "error",
        "cost_ms",
        "created_at",
        "updated_at",
    }

    index_names = {index["name"] for index in inspector.get_indexes("tasks")}
    assert {"ix_tasks_status", "ix_tasks_created_at", "ix_tasks_updated_at"} <= index_names

    with db.session() as session:
        version = session.execute(text("select version_num from alembic_version")).scalar_one()
    assert version == "20260213_0001"


def test_run_migrations_marks_skip_logging_config(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def _fake_upgrade(config, revision):  # type: ignore[no-untyped-def]
        captured["skip_logging_config"] = config.attributes.get("skip_logging_config")
        captured["revision"] = revision

    monkeypatch.setattr(migrations.command, "upgrade", _fake_upgrade)
    run_migrations("sqlite:///tmp/test_skip_logging.db")

    assert captured["skip_logging_config"] is True
    assert captured["revision"] == "head"
