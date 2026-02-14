from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from app.services.config_manager import ModelConfig
from app.services.model_client import ModelCallResult
from app.services.result_aggregator import enforce_response_format, parse_output_text


def _normalize_output(
    call_result: ModelCallResult,
    response_format: dict[str, Any] | None,
    source_payload: dict[str, Any] | list[Any] | str | None = None,
) -> dict[str, Any] | list[Any] | str | None:
    parsed_output = parse_output_text(call_result.content)
    return _normalize_parsed_output(
        parsed_output=parsed_output,
        response_format=response_format,
        source_payload=source_payload if source_payload is not None else call_result.content,
    )


def _normalize_parsed_output(
    parsed_output: dict[str, Any] | list[Any] | None,
    response_format: dict[str, Any] | None,
    source_payload: dict[str, Any] | list[Any] | str,
) -> dict[str, Any] | list[Any] | str | None:
    if response_format is None:
        if parsed_output is not None:
            return parsed_output
        if isinstance(source_payload, str):
            return source_payload
        return json.dumps(source_payload, ensure_ascii=False)

    base: dict[str, Any]
    if isinstance(parsed_output, dict):
        base = dict(parsed_output)
    else:
        base = {}

    for key in response_format:
        base.setdefault(key, None)

    candidates = _extract_response_candidates(source_payload=source_payload, target_keys=list(response_format.keys()))
    for key in response_format:
        should_fill = _should_fill_value(base.get(key)) or _is_low_quality_value(key=key, value=base.get(key))
        if should_fill:
            candidate = candidates.get(key)
            if candidate is not None:
                base[key] = candidate
            else:
                base[key] = None

    return enforce_response_format(base, response_format)


def _build_final_structuring_prompt(
    base_prompt: str,
    extracted_payload: dict[str, Any] | list[Any] | str,
    response_format: dict[str, Any] | None,
) -> str:
    payload_text = (
        json.dumps(extracted_payload, ensure_ascii=False, indent=2)
        if isinstance(extracted_payload, (dict, list))
        else str(extracted_payload)
    )

    key_list = list(response_format.keys()) if isinstance(response_format, dict) else []
    key_text = ", ".join(key_list) if key_list else "(no fixed keys)"
    schema_hint = {
        key: "<extract_from_input_or_null_if_missing>"
        for key in key_list
    }
    schema_text = json.dumps(schema_hint, ensure_ascii=False, indent=2)
    alias_hints = _build_field_alias_hints(key_list)
    alias_text = json.dumps(alias_hints, ensure_ascii=False, indent=2)

    return (
        f"{base_prompt}\n\n"
        "Output requirements:\n"
        "1. Return exactly one JSON object and nothing else.\n"
        f"2. Required keys: {key_text}\n"
        "3. Fill each key from the input whenever evidence exists.\n"
        "4. Use null only when a value truly cannot be found.\n"
        "5. Do not add Markdown, code fences, or explanations.\n\n"
        "Field alias hints (for mapping equivalent labels):\n"
        f"{alias_text}\n\n"
        "Target schema hint:\n"
        f"{schema_text}\n\n"
        "Input extracted results:\n"
        f"{payload_text}"
    )


def _build_field_alias_hints(keys: list[str]) -> dict[str, list[str]]:
    alias_map: dict[str, list[str]] = {}
    for key in keys:
        lowered = key.lower()
        hints: list[str] = []
        if "order" in lowered and ("no" in lowered or "id" in lowered):
            hints.extend(["order_no", "order id", "订单号", "合同编号", "编号", "invoice_number"])
        if "seller" in lowered or "vendor" in lowered:
            hints.extend(
                [
                    "seller",
                    "vendor",
                    "supplier",
                    "merchant",
                    "卖方",
                    "供方",
                    "甲方",
                    "甲方名称",
                    "甲方（用人单位）名称",
                    "用人单位",
                ],
            )
        if "buyer" in lowered or "customer" in lowered:
            hints.extend(
                [
                    "buyer",
                    "customer",
                    "purchaser",
                    "买方",
                    "需方",
                    "乙方",
                    "乙方名称",
                    "乙方（劳动者）名称",
                    "劳动者",
                    "员工",
                ],
            )
        alias_map[key] = hints or [key]
    return alias_map


def _extract_response_candidates(
    source_payload: dict[str, Any] | list[Any] | str,
    target_keys: list[str],
) -> dict[str, Any]:
    alias_hints = _build_field_alias_hints(target_keys)
    key_value_pairs = list(_flatten_payload_pairs(source_payload))
    text_blob = _payload_to_text(source_payload)

    extracted: dict[str, Any] = {}
    for target in target_keys:
        aliases = _unique_aliases([target, *(alias_hints.get(target) or [])])

        for alias in aliases:
            for key_path, raw_value in key_value_pairs:
                if not _matches_alias(key_path, alias):
                    continue
                candidate = _sanitize_candidate_value(raw_value)
                if _is_candidate_usable_for_target(target_key=target, candidate=candidate):
                    extracted[target] = candidate
                    break
            if target in extracted:
                break

        if target in extracted:
            continue
        for alias in aliases:
            candidate = _extract_value_from_text(text_blob=text_blob, alias=alias)
            if _is_candidate_usable_for_target(target_key=target, candidate=candidate):
                extracted[target] = candidate
                break

    return extracted


def _flatten_payload_pairs(
    node: dict[str, Any] | list[Any] | str | int | float | bool | None,
    prefix: str = "",
) -> list[tuple[str, Any]]:
    if isinstance(node, dict):
        items: list[tuple[str, Any]] = []
        for key, value in node.items():
            key_text = str(key)
            path = f"{prefix}.{key_text}" if prefix else key_text
            if isinstance(value, (dict, list)):
                items.extend(_flatten_payload_pairs(value, prefix=path))
            else:
                items.append((path, value))
        return items
    if isinstance(node, list):
        items: list[tuple[str, Any]] = []
        for index, value in enumerate(node):
            path = f"{prefix}[{index}]" if prefix else f"[{index}]"
            if isinstance(value, (dict, list)):
                items.extend(_flatten_payload_pairs(value, prefix=path))
            else:
                items.append((path, value))
        return items
    return [(prefix or "value", node)]


def _payload_to_text(source_payload: dict[str, Any] | list[Any] | str) -> str:
    if isinstance(source_payload, str):
        return source_payload
    return json.dumps(source_payload, ensure_ascii=False)


def _unique_aliases(aliases: list[str]) -> list[str]:
    seen: set[str] = set()
    ordered: list[str] = []
    for alias in sorted(aliases, key=len, reverse=True):
        clean = alias.strip()
        if not clean:
            continue
        if clean in seen:
            continue
        seen.add(clean)
        ordered.append(clean)
    return ordered


def _matches_alias(key_path: str, alias: str) -> bool:
    key_norm = _normalize_label(key_path)
    alias_norm = _normalize_label(alias)
    if not key_norm or not alias_norm:
        return False
    return key_norm == alias_norm or alias_norm in key_norm


def _normalize_label(value: str) -> str:
    return re.sub(r"[\s_:/：,，。;；()（）\[\]{}<>《》\"'`.-]+", "", value).lower()


def _extract_value_from_text(text_blob: str, alias: str) -> str | None:
    alias_patterns = [
        re.compile(rf"[\"“”]?{re.escape(alias)}[\"“”]?\s*[：:]\s*[\"“”]?([^\n\r\"，,；;}}]{{1,200}})"),
        re.compile(rf"{re.escape(alias)}[^\n\r:：]{{0,20}}[：:]\s*([^\n\r，,；;]{{1,200}})"),
    ]
    for pattern in alias_patterns:
        match = pattern.search(text_blob)
        if not match:
            continue
        candidate = _sanitize_candidate_value(match.group(1))
        if candidate is not None:
            return candidate
    for raw_line in text_blob.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        for sep in ("：", ":"):
            if sep not in line:
                continue
            left, right = line.split(sep, maxsplit=1)
            if not _matches_alias(left, alias):
                continue
            candidate = _sanitize_candidate_value(right)
            if candidate is not None:
                return candidate
    return None


def _sanitize_candidate_value(value: Any) -> str | int | float | bool | None:
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value
    text = str(value).strip()
    if not text:
        return None
    if text.startswith("```"):
        text = text.strip("`").strip()
    text = text.replace("\\n", "\n").strip()
    text = text.strip("\"'` \t")
    text = re.sub(r'^[\\"\'{}\[\],;:]+', "", text).strip()
    text = re.sub(r'[\\"\'{}\[\],;:]+$', "", text).strip()
    text = re.split(r"[，,；;\n\r]", text, maxsplit=1)[0].strip()
    if not text:
        return None
    if re.fullmatch(r"[\\\"'{}\[\],:;]+", text):
        return None
    if _looks_like_placeholder(text):
        return None
    lowered = text.lower()
    if lowered.startswith("return json only and include keys"):
        return None
    if lowered in {"null", "none", "n/a", "na", "unknown", "nil"}:
        return None
    return text


def _looks_like_placeholder(text: str) -> bool:
    return bool(re.match(r"^\{\{[^{}]+\}\}$", text.strip()))


def _should_fill_value(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        clean = value.strip()
        return (not clean) or _looks_like_placeholder(clean)
    return False


def _is_low_quality_value(key: str, value: Any) -> bool:
    if not isinstance(value, str):
        return False
    clean = value.strip()
    if not clean:
        return True
    if re.fullmatch(r"[\\\"'{}\[\],:;]+", clean):
        return True
    lowered_key = key.lower()
    looks_like_name_field = ("name" in lowered_key) or ("buyer" in lowered_key) or ("seller" in lowered_key) or ("名称" in key)
    if looks_like_name_field and len(clean) > 80:
        return True
    if looks_like_name_field and ("经营场所" in clean or "工作地点范围" in clean):
        return True
    return False


def _is_candidate_usable_for_target(target_key: str, candidate: Any) -> bool:
    if candidate is None:
        return False
    if not isinstance(candidate, str):
        return True
    clean = candidate.strip()
    if not clean:
        return False
    lowered_key = target_key.lower()
    looks_like_name_field = ("name" in lowered_key) or ("buyer" in lowered_key) or ("seller" in lowered_key) or ("姓名" in target_key) or ("名称" in target_key)
    if looks_like_name_field:
        if len(clean) > 40:
            return False
        blocked_fragments = ("经营场所", "工作地点", "中华人民共和国", "甲乙双方", "合同期限")
        if any(fragment in clean for fragment in blocked_fragments):
            return False
    return True


def _resolve_route_output_key(config: ModelConfig, sub_config_name: str) -> str:
    for rule in config.args.route_rules or []:
        if rule.config == sub_config_name and rule.output_key:
            return rule.output_key
    return sub_config_name


def _is_final_structuring_enabled(config: ModelConfig) -> bool:
    setting = config.args.final_llm_structuring
    return bool(setting and setting.enabled and setting.model)


def _is_route_pdf_task(file_name: str, config: ModelConfig) -> bool:
    return Path(file_name).suffix.lower() == ".pdf" and config.args.use_pdf_mode == "route"


def _merge_usages(usages: list[dict[str, int]]) -> dict[str, int] | None:
    if not usages:
        return None
    prompt_tokens = sum(int(item.get("prompt_tokens", 0)) for item in usages)
    completion_tokens = sum(int(item.get("completion_tokens", 0)) for item in usages)
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
    }
