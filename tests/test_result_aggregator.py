import pytest

from app.services.model_client import ModelClientError
from app.services.result_aggregator import enforce_response_format, parse_output_text


def test_parse_output_text_returns_none_for_plain_text() -> None:
    assert parse_output_text("not-json") is None


def test_parse_output_text_extracts_json_with_tail_text() -> None:
    text = '{"a": 1}\n\n### 说明\n不是json'
    assert parse_output_text(text) == {"a": 1}


def test_parse_output_text_extracts_json_from_fence() -> None:
    text = "以下是结果\n```json\n{\"a\": 2}\n```\nEND"
    assert parse_output_text(text) == {"a": 2}


def test_enforce_response_format_raises_on_missing_key() -> None:
    with pytest.raises(ModelClientError, match="missing keys"):
        enforce_response_format(
            parsed_output={"invoice_no": "A1"},
            response_format={"invoice_no": None, "date": "2026-01-01"},
        )


def test_enforce_response_format_coerces_types() -> None:
    output = enforce_response_format(
        parsed_output={
            "count": "12",
            "amount": "10.5",
            "date": "2026/02/13",
        },
        response_format={
            "count": 0,
            "amount": 0.0,
            "date": "2026-01-01",
        },
    )
    assert output == {
        "count": 12,
        "amount": 10.5,
        "date": "2026-02-13",
    }
