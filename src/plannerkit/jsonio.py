"""Strict, resource-bounded JSON for an untrusted plan candidate."""
import json
import math
from dataclasses import dataclass

from .errors import PlanError


@dataclass(frozen=True)
class Limits:
    max_candidate_bytes: int = 16_384
    max_instruction_bytes: int = 4_096
    max_request_bytes: int = 65_536
    max_actions: int = 8
    max_depth: int = 24
    max_nodes: int = 2_048

    def __post_init__(self) -> None:
        ceilings = {
            "max_candidate_bytes": 1_048_576,
            "max_instruction_bytes": 65_536,
            "max_request_bytes": 1_048_576,
            "max_actions": 64,
            "max_depth": 64,
            "max_nodes": 65_536,
        }
        for name, ceiling in ceilings.items():
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= ceiling:
                raise ValueError(f"Invalid {name}")


def canonical_json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise PlanError("duplicate_json_key")
        result[key] = value
    return result


def _constant(_):
    raise PlanError("nonfinite_number")


def _integer(text):
    if len(text.lstrip("-")) > 128:
        raise PlanError("numeric_limit")
    return int(text)


def _decimal(text):
    value = float(text)
    if not math.isfinite(value):
        raise PlanError("nonfinite_number")
    return value


def _check_depth(text: str, limit: int) -> None:
    depth, quoted, escaped = 0, False, False
    for char in text:
        if quoted:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                quoted = False
        elif char == '"':
            quoted = True
        elif char in "{[":
            depth += 1
            if depth > limit:
                raise PlanError("depth_limit")
        elif char in "}]":
            depth -= 1
            if depth < 0:
                raise PlanError("invalid_json")


def _check_nodes(value, limit):
    pending = [value]
    size = 0
    while pending:
        node = pending.pop()
        size += 1
        if size > limit:
            raise PlanError("node_limit")
        if type(node) is dict:
            pending.extend(node.keys())
            pending.extend(node.values())
        elif type(node) is list:
            pending.extend(node)
        elif type(node) is str:
            try:
                node.encode("utf-8")
            except UnicodeError:
                raise PlanError("invalid_unicode") from None


def decode_candidate(candidate: str | bytes, limits: Limits) -> dict:
    if type(candidate) not in {str, bytes}:
        raise PlanError("candidate_type")
    if len(candidate) > limits.max_candidate_bytes:
        raise PlanError("candidate_bytes")
    try:
        data = candidate if type(candidate) is bytes else candidate.encode("utf-8")
        if len(data) > limits.max_candidate_bytes:
            raise PlanError("candidate_bytes")
        text = data.decode("utf-8")
    except UnicodeError:
        raise PlanError("invalid_unicode") from None
    _check_depth(text, limits.max_depth)
    try:
        parsed = json.loads(text, object_pairs_hook=_unique_object, parse_constant=_constant,
                            parse_int=_integer, parse_float=_decimal)
    except PlanError:
        raise
    except (ValueError, RecursionError, OverflowError):
        raise PlanError("invalid_json") from None
    if type(parsed) is not dict:
        raise PlanError("candidate_object_required")
    _check_nodes(parsed, limits.max_nodes)
    return parsed
