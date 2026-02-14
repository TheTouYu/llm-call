from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config


def run_migrations(database_url: str) -> None:
    project_root = Path(__file__).resolve().parents[2]
    alembic_ini = project_root / "alembic.ini"

    config = Config(str(alembic_ini))
    config.set_main_option("script_location", str(project_root / "app/db/alembic"))
    config.set_main_option("sqlalchemy.url", database_url)
    # Keep service logging configuration unchanged during runtime migrations.
    config.attributes["skip_logging_config"] = True
    command.upgrade(config, "head")
