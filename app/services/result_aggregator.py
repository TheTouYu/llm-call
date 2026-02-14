from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
import re
from typing import Any

from app.services.model_client import ModelClientError


_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class AggregatedResult:
    output_text: str
    output: dict[str, Any] | list[Any] | None


def parse_output_text(output_text: str) -> dict[str, Any] | list[Any] | None:
    parsed = _parse_json_candidate(output_text)
    if isinstance(parsed, (dict, list)):
        return parsed

    for candidate in _extract_fenced_blocks(output_text):
        parsed = _parse_json_candidate(candidate)
        if isinstance(parsed, (dict, list)):
            return parsed

    candidate = _extract_first_balanced_json(output_text)
    if candidate is None:
        return None
    parsed = _parse_json_candidate(candidate)
    if isinstance(parsed, (dict, list)):
        return parsed
    return None


def enforce_response_format(
    parsed_output: dict[str, Any] | list[Any] | None,
    response_format: dict[str, Any] | None,
) -> dict[str, Any] | list[Any] | None:
    if response_format is None:
        return parsed_output
    if not isinstance(parsed_output, dict):
        raise ModelClientError("RESPONSE_FORMAT_MISMATCH: output is not a JSON object")

    missing_keys = [key for key in response_format if key not in parsed_output]
    if missing_keys:
        raise ModelClientError(f"RESPONSE_FORMAT_MISMATCH: missing keys: {missing_keys}")

    normalized: dict[str, Any] = {}
    for key, expected_example in response_format.items():
        normalized[key] = _coerce_value(parsed_output.get(key), expected_example, key)

    # Keep extra keys for compatibility with downstream consumers.
    for key, value in parsed_output.items():
        if key not in normalized:
            normalized[key] = value
    return normalized


def aggregate_route_outputs(
    subtask_outputs: list[tuple[str, Any]],
) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for output_key, output in subtask_outputs:
        merged[output_key] = output
    return merged


def _coerce_value(value: Any, expected_example: Any, field_name: str) -> Any:
    if expected_example is None or value is None:
        return value

    if _looks_like_date_example(expected_example):
        if isinstance(value, str):
            parsed = _normalize_date(value)
            if parsed:
                return parsed
        raise ModelClientError(f"RESPONSE_FORMAT_MISMATCH: invalid date field '{field_name}'")

    expected_type = type(expected_example)
    if isinstance(value, expected_type):
        return value

    try:
        if expected_type is int:
            if isinstance(value, str):
                return int(value.replace(",", "").strip())
            if isinstance(value, float):
                return int(value)
        if expected_type is float:
            if isinstance(value, str):
                return float(value.replace(",", "").strip())
            if isinstance(value, int):
                return float(value)
        if expected_type is bool:
            if isinstance(value, str):
                lowered = value.strip().lower()
                if lowered in {"true", "1", "yes", "y"}:
                    return True
                if lowered in {"false", "0", "no", "n"}:
                    return False
        if expected_type is str:
            return str(value)
    except (TypeError, ValueError):
        raise ModelClientError(f"RESPONSE_FORMAT_MISMATCH: cannot coerce field '{field_name}'")

    raise ModelClientError(f"RESPONSE_FORMAT_MISMATCH: type mismatch for field '{field_name}'")


def _looks_like_date_example(example: Any) -> bool:
    return isinstance(example, str) and bool(_DATE_RE.match(example))


def _normalize_date(raw: str) -> str | None:
    raw = raw.strip()
    if _DATE_RE.match(raw):
        return raw
    for fmt in ("%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_json_candidate(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def _extract_fenced_blocks(raw: str) -> list[str]:
    blocks: list[str] = []
    for match in re.finditer(r"```(?:json)?\s*([\s\S]*?)```", raw, flags=re.IGNORECASE):
        block = match.group(1).strip()
        if block:
            blocks.append(block)
    return blocks


def _extract_first_balanced_json(raw: str) -> str | None:
    start = -1
    opener = ""
    for idx, char in enumerate(raw):
        if char in "{[":
            start = idx
            opener = char
            break
    if start < 0:
        return None

    closer = "}" if opener == "{" else "]"
    depth = 0
    in_string = False
    escaped = False
    for idx in range(start, len(raw)):
        char = raw[idx]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == "\"":
                in_string = False
            continue

        if char == "\"":
            in_string = True
            continue
        if char == opener:
            depth += 1
            continue
        if char == closer:
            depth -= 1
            if depth == 0:
                return raw[start : idx + 1]
    return None
