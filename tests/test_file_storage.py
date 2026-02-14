from pathlib import Path

import pytest

from app.services.file_storage import temp_file_manager


def test_save_and_cleanup_temp_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_UPLOAD_TEMP_DIR", "tmp/uploads-test")
    save_path = temp_file_manager.save_bytes(file_name="a.jpg", payload=b"123")
    assert save_path.exists()
    assert save_path.read_bytes() == b"123"

    temp_file_manager.cleanup(save_path)
    assert not save_path.exists()

    upload_dir = Path("tmp/uploads-test")
    if upload_dir.exists():
        for file_path in upload_dir.glob("*"):
            if file_path.is_file():
                file_path.unlink()
        upload_dir.rmdir()
