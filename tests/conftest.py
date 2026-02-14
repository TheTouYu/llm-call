from pathlib import Path

import pytest

from app.services.security import api_rate_limiter
from app.services.task_store import task_store


@pytest.fixture(autouse=True)
def clear_task_store() -> None:
    task_store.clear()
    api_rate_limiter.clear()
    upload_dir = Path("tmp/uploads")
    if upload_dir.exists():
        for file_path in upload_dir.glob("*"):
            if file_path.is_file():
                file_path.unlink()
