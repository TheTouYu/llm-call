from pathlib import Path
import time

import pytest

from app.services.config_manager import ConfigLoadError, ConfigManager


def _write(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


def test_load_config_and_expand_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_API_KEY", "secret-token")
    config_file = tmp_path / "configs.json"
    _write(
        config_file,
        """
{
  "demo": {
    "_args": {
      "model": "qwen-test",
      "apikey": "${TEST_API_KEY}",
      "_type": "dashscope-ocr"
    }
  }
}
""".strip(),
    )

    manager = ConfigManager(tmp_path)
    manager.load_all()

    config = manager.get("demo")
    assert config is not None
    assert config.args.apikey == "secret-token"
    assert config.args.type_ == "dashscope-ocr"


def test_detect_config_cycle(tmp_path: Path) -> None:
    config_file = tmp_path / "cycle.json"
    _write(
        config_file,
        """
{
  "a": {
    "_args": {
      "model": "m1",
      "use_pdf_mode": "route",
      "route_rules": [{"pages": [0], "config": "b"}]
    }
  },
  "b": {
    "_args": {
      "model": "m2",
      "use_pdf_mode": "route",
      "route_rules": [{"pages": [0], "config": "a"}]
    }
  }
}
""".strip(),
    )
    manager = ConfigManager(tmp_path)

    with pytest.raises(ConfigLoadError, match="Detected config cycle"):
        manager.load_all()


def test_hot_reload_on_file_change(tmp_path: Path) -> None:
    config_file = tmp_path / "hot.json"
    _write(
        config_file,
        """
{
  "base": {
    "_args": {"model": "m1"}
  }
}
""".strip(),
    )
    manager = ConfigManager(tmp_path)
    manager.load_all()
    assert manager.list_names() == ["base"]

    manager.start_hot_reload()
    try:
        _write(
            config_file,
            """
{
  "base": {
    "_args": {"model": "m1"}
  },
  "invoice": {
    "_args": {"model": "m2"}
  }
}
""".strip(),
        )

        for _ in range(40):
            if "invoice" in manager.list_names():
                break
            time.sleep(0.05)
        assert "invoice" in manager.list_names()
    finally:
        manager.stop_hot_reload()


def test_upsert_and_delete_managed_config(tmp_path: Path) -> None:
    config_file = tmp_path / "base.json"
    _write(
        config_file,
        """
{
  "base": {
    "_args": {"model": "m1"}
  }
}
""".strip(),
    )
    manager = ConfigManager(tmp_path)
    manager.load_all()

    saved = manager.upsert("invoice_new", {"_args": {"model": "m2", "temperature": 0.1}})
    assert saved.args.model == "m2"
    assert "invoice_new" in manager.list_names()
    assert (tmp_path / "managed" / "invoice_new.json").exists()

    deleted = manager.delete("invoice_new")
    assert deleted is True
    assert "invoice_new" not in manager.list_names()
    assert not (tmp_path / "managed" / "invoice_new.json").exists()


def test_delete_referenced_config_is_rejected(tmp_path: Path) -> None:
    config_file = tmp_path / "flow.json"
    _write(
        config_file,
        """
{
  "base": {
    "_args": {"model": "m1"}
  },
  "route": {
    "_args": {
      "model": "m2",
      "use_pdf_mode": "route",
      "route_rules": [{"pages": [0], "config": "base"}]
    }
  }
}
""".strip(),
    )
    manager = ConfigManager(tmp_path)
    manager.load_all()

    with pytest.raises(ConfigLoadError, match="route_rules references missing config"):
        manager.delete("base")


def test_final_structuring_requires_model(tmp_path: Path) -> None:
    config_file = tmp_path / "final.json"
    _write(
        config_file,
        """
{
  "demo": {
    "_args": {
      "model": "deepseek/deepseek-ocr-2",
      "final_llm_structuring": {
        "enabled": true
      }
    },
    "response_format": {
      "order_no": null
    }
  }
}
""".strip(),
    )
    manager = ConfigManager(tmp_path)
    with pytest.raises(ConfigLoadError, match="final_llm_structuring.model is required"):
        manager.load_all()


def test_final_structuring_requires_response_format(tmp_path: Path) -> None:
    config_file = tmp_path / "final.json"
    _write(
        config_file,
        """
{
  "demo": {
    "_args": {
      "model": "deepseek/deepseek-ocr-2",
      "final_llm_structuring": {
        "enabled": true,
        "model": "bytedance-seed/seed-1.6-flash"
      }
    }
  }
}
""".strip(),
    )
    manager = ConfigManager(tmp_path)
    with pytest.raises(ConfigLoadError, match="requires response_format"):
        manager.load_all()
