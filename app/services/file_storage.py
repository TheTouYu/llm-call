from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.config import get_settings


class TempFileManager:
    def save_bytes(self, file_name: str, payload: bytes) -> Path:
        target_dir = self._target_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        suffix = Path(file_name).suffix.lower()
        save_path = target_dir / f"{uuid4().hex}{suffix}"
        save_path.write_bytes(payload)
        return save_path

    @staticmethod
    def cleanup(path: Path) -> None:
        try:
            if path.exists():
                path.unlink()
        except OSError:
            # Cleanup is best-effort and should not break request handling.
            pass

    def cleanup_stale_files(self, max_age_seconds: int = 24 * 3600) -> None:
        target_dir = self._target_dir()
        if not target_dir.exists():
            return
        now_ts = datetime.now(timezone.utc).timestamp()
        for file_path in target_dir.iterdir():
            if not file_path.is_file():
                continue
            age = now_ts - file_path.stat().st_mtime
            if age > max_age_seconds:
                self.cleanup(file_path)

    @staticmethod
    def _target_dir() -> Path:
        return Path(get_settings().upload_temp_dir)


temp_file_manager = TempFileManager()
