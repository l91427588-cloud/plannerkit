"""A closed catalog of inert tool declarations, independent of any executor."""
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import math
import re
from types import MappingProxyType

from .errors import PlanError


NAME_PATTERN = r"[a-zA-Z][a-zA-Z0-9_]{0,39}"
_TYPES = {"string", "integer", "number", "boolean", "null", "object", "array"}


def valid_name(value) -> bool:
    return type(value) is str and re.fullmatch(NAME_PATTERN, value) is not None


@dataclass(frozen=True)
class Field:
    """Required JSON field. Nested objects are closed and have named required fields."""

    kind: str
    maximum: int | None = None
    choices: tuple[str, ...] = ()
    fields: Mapping[str, "Field"] = field(default_factory=dict)
    item: "Field | None" = None

    def __post_init__(self) -> None:
        if self.kind not in _TYPES:
            raise ValueError("Unknown field type")
        maximum = self.maximum
        if self.kind in {"string", "array"}:
            ceiling = 16_384 if self.kind == "string" else 256
            if maximum is None:
                maximum = 4_096 if self.kind == "string" else 64
            if type(maximum) is not int or not 0 <= maximum <= ceiling:
                raise ValueError("Invalid field length")
        elif maximum is not None:
            raise ValueError("This field has no length limit")
        choices = tuple(self.choices)
        if choices and (self.kind != "string" or len(choices) > 32 or
                        any(type(choice) is not str or len(choice) > maximum for choice in choices)
                        or len(set(choices)) != len(choices)):
            raise ValueError("Invalid string choices")
        declared = _named_fields(self.fields)
        if declared and self.kind != "object":
            raise ValueError("Only objects may declare fields")
        if self.kind == "array":
            if not isinstance(self.item, Field):
                raise ValueError("Arrays require an item field")
        elif self.item is not None:
            raise ValueError("Only arrays may declare an item field")
        object.__setattr__(self, "maximum", maximum)
        object.__setattr__(self, "choices", choices)
        object.__setattr__(self, "fields", declared)

    def schema(self) -> dict:
        result = {"type": self.kind}
        if self.kind == "string":
            result["maxLength"] = self.maximum
            if self.choices:
                result["enum"] = list(self.choices)
        elif self.kind == "array":
            result.update(maxItems=self.maximum, items=self.item.schema())
        elif self.kind == "object":
            return closed_object({name: child.schema() for name, child in self.fields.items()})
        return result

    def accepts(self, source: "Field") -> bool:
        """Return whether the declared output promises values this input accepts."""
        if source.kind == "integer" and self.kind == "number":
            return True
        if self.kind != source.kind:
            return False
        if self.kind == "string":
            return source.maximum <= self.maximum and (
                not self.choices or bool(source.choices) and set(source.choices) <= set(self.choices)
            )
        if self.kind == "array":
            return source.maximum <= self.maximum and self.item.accepts(source.item)
        if self.kind == "object":
            return self.fields.keys() == source.fields.keys() and all(
                self.fields[key].accepts(source.fields[key]) for key in self.fields
            )
        return True

    def validate(self, value, path: tuple) -> None:
        kind = self.kind
        if kind == "string":
            valid = type(value) is str and len(value) <= self.maximum and (
                not self.choices or value in self.choices
            )
        elif kind == "number":
            valid = type(value) is int or (type(value) is float and math.isfinite(value))
        elif kind == "integer":
            valid = type(value) is int
        elif kind == "boolean":
            valid = type(value) is bool
        elif kind == "null":
            valid = value is None
        elif kind == "array":
            valid = type(value) is list and len(value) <= self.maximum
            if valid:
                for index, child in enumerate(value):
                    self.item.validate(child, path + (index,))
        else:
            valid = type(value) is dict and value.keys() == self.fields.keys()
            if valid:
                for key, child in self.fields.items():
                    child.validate(value[key], path + (key,))
        if not valid:
            raise PlanError("field_value", path)


def _named_fields(fields: Mapping[str, Field]) -> Mapping[str, Field]:
    result = dict(fields)
    if len(result) > 32 or any(not valid_name(name) or not isinstance(spec, Field)
                              for name, spec in result.items()):
        raise ValueError("Invalid field declarations")
    return MappingProxyType(result)


def closed_object(fields: dict) -> dict:
    return {"type": "object", "properties": fields, "required": sorted(fields), "additionalProperties": False}


def _bounded_field_tree(fields: Iterable[Field]) -> None:
    pending = [(item, 1) for item in fields]
    count = 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if count > 256 or depth > 12:
            raise ValueError("Tool field declarations exceed their bounds")
        pending.extend((child, depth + 1) for child in item.fields.values())
        if item.item is not None:
            pending.append((item.item, depth + 1))


@dataclass(frozen=True)
class ToolSpec:
    name: str
    inputs: Mapping[str, Field] = field(default_factory=dict)
    outputs: Mapping[str, Field] = field(default_factory=dict)
    reference_inputs: frozenset[str] = frozenset()
    description: str = ""

    def __post_init__(self) -> None:
        if not valid_name(self.name) or type(self.description) is not str or len(self.description) > 300:
            raise ValueError("Invalid tool declaration")
        inputs, outputs = _named_fields(self.inputs), _named_fields(self.outputs)
        references = frozenset(self.reference_inputs)
        if not references <= inputs.keys():
            raise ValueError("Reference inputs must be registered")
        _bounded_field_tree((*inputs.values(), *outputs.values()))
        object.__setattr__(self, "inputs", inputs)
        object.__setattr__(self, "outputs", outputs)
        object.__setattr__(self, "reference_inputs", references)


class ToolRegistry:
    """An immutable snapshot of tool specs. No Python callables or imports per tool."""

    __slots__ = ("_tools",)

    def __init__(self, specs: Iterable[ToolSpec]) -> None:
        tools = {}
        for spec in specs:
            if not isinstance(spec, ToolSpec) or spec.name in tools or len(tools) >= 64:
                raise ValueError("Duplicate, invalid or excessive tool registration")
            tools[spec.name] = spec
        object.__setattr__(self, "_tools", MappingProxyType(tools))

    def __setattr__(self, name, value):
        raise AttributeError("ToolRegistry is immutable")

    def __delattr__(self, name):
        raise AttributeError("ToolRegistry is immutable")

    def __getitem__(self, name: str) -> ToolSpec:
        return self._tools[name]

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    def subset(self, names: Iterable[str]) -> tuple[ToolSpec, ...]:
        selected = set()
        for name in names:
            if not valid_name(name) or name not in self._tools:
                raise PlanError("unknown_capability")
            selected.add(name)
        return tuple(self._tools[name] for name in sorted(selected))
