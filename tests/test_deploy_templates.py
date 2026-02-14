from pathlib import Path
import subprocess


def test_env_example_contains_required_keys() -> None:
    env_example = Path(".env.example").read_text(encoding="utf-8")
    assert "APP_MODEL_BASE_URL=" in env_example
    assert "APP_MODEL_API_KEY=" in env_example
    assert "APP_TASK_STORE_BACKEND=" in env_example
    assert "APP_TASK_STORE_DB_URL=" in env_example


def test_check_env_script_passes_for_env_example() -> None:
    result = subprocess.run(
        ["bash", "scripts/check_env.sh", ".env.example"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "OK: env template check passed" in result.stdout
