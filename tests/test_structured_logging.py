import logging

from app.services import structured_logging


def test_configure_logging_sets_app_loggers(monkeypatch) -> None:
    monkeypatch.setattr(structured_logging, "_CONFIGURED", False)
    structured_logging.configure_logging("INFO")

    for name in ("app", "app.request", "app.task", "app.model"):
        logger = logging.getLogger(name)
        assert logger.propagate is True
        assert logger.level == logging.INFO
        assert logger.disabled is False


def test_configure_logging_force_reconfigures_level(monkeypatch) -> None:
    monkeypatch.setattr(structured_logging, "_CONFIGURED", False)
    structured_logging.configure_logging("INFO")
    structured_logging.configure_logging("ERROR", force=True)

    assert logging.getLogger().level == logging.ERROR
    assert logging.getLogger("app.task").level == logging.ERROR
