from __future__ import annotations

import re
from typing import Any

import yaml


TYPED_LIST_RE = re.compile(r"^(?P<name>\S+)\s+\[(?P<type>[^\]]+)\]$")
NUMERIC_VALUE_RE = re.compile(
    r"^\s*(?:data|value)\s*:\s*(?P<value>[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)\s*$"
)


def parse_simple_list(text: str) -> list[str]:
    return sorted((line.strip() for line in text.splitlines() if line.strip()), key=str.lower)


def parse_typed_list(text: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = TYPED_LIST_RE.match(line)
        if not match:
            continue
        items.append((match.group("name"), match.group("type")))
    return sorted(items, key=lambda item: item[0].lower())


def parse_param_list(text: str) -> list[tuple[str, str]]:
    items: list[tuple[str, str]] = []
    current_node: str | None = None
    for raw_line in text.splitlines():
        if not raw_line.strip():
            continue
        if not raw_line.startswith(" ") and raw_line.rstrip().endswith(":"):
            current_node = raw_line.rstrip()[:-1]
            continue
        if current_node is None:
            continue
        parameter = raw_line.strip()
        if parameter:
            items.append((current_node, parameter))
    return sorted(items, key=lambda item: (item[0].lower(), item[1].lower()))


def parse_param_value(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return ""
    for line in reversed(lines):
        if ": " in line:
            return line.split(": ", 1)[1]
    return lines[-1]


def extract_numeric_sample(line: str) -> float | None:
    match = NUMERIC_VALUE_RE.match(line)
    if not match:
        return None
    try:
        return float(match.group("value"))
    except ValueError:
        return None


def parse_topic_numeric_fields(text: str) -> dict[str, float]:
    try:
        payload = yaml.safe_load(text)
    except yaml.YAMLError:
        return {}

    flattened: dict[str, float] = {}

    def walk(value: Any, path: str) -> None:
        if isinstance(value, bool):
            return
        if isinstance(value, (int, float)):
            flattened[path or "value"] = float(value)
            return
        if isinstance(value, dict):
            for key, child in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                walk(child, child_path)
            return
        if isinstance(value, list):
            for index, child in enumerate(value):
                child_path = f"{path}[{index}]" if path else f"[{index}]"
                walk(child, child_path)

    walk(payload, "")
    return flattened


def parse_numeric_scalar_text(text: str) -> float | None:
    try:
        payload = yaml.safe_load(text)
    except yaml.YAMLError:
        return None
    if isinstance(payload, bool):
        return None
    if isinstance(payload, (int, float)):
        return float(payload)
    if isinstance(payload, dict) and len(payload) == 1:
        value = next(iter(payload.values()))
        if isinstance(value, bool):
            return None
        if isinstance(value, (int, float)):
            return float(value)
    return None
