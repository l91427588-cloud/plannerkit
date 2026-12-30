"""Build bounded requests and validate whole plans without dispatching tools."""
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
import json
import math
from types import MappingProxyType

from .errors import PlanError
from .jsonio import Limits, canonical_json, decode_candidate
from .registry import Field, ToolRegistry, ToolSpec, closed_object, valid_name
from .routing import Decision, RouteKind, Router


def _freeze(value):
    if type(value) is dict and all(type(key) is str for key in value):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if type(value) is list:
        return tuple(_freeze(item) for item in value)
    if type(value) in {str, int, bool, type(None)}:
        return value
    if type(value) is float and math.isfinite(value):
        return value
    raise ValueError("Expected JSON data")


def _json_value(value):
    if isinstance(value, Mapping):
        return {key: _json_value(child) for key, child in value.items()}
    if type(value) is tuple:
        return [_json_value(item) for item in value]
    if type(value) is OutputRef:
        return {"$from_step": value.step, "output": value.output}
    return value


@dataclass(frozen=True)
class Context:
    """Host-authenticated identity. The caller establishes it outside model output."""

    actor: str
    tenant: str
    permissions: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        permissions = frozenset(self.permissions)
        labels = (self.actor, self.tenant, *permissions)
        if len(permissions) > 64 or any(type(label) is not str or not label.strip() or len(label) > 128
                                       for label in labels):
            raise ValueError("Invalid trusted context")
        object.__setattr__(self, "permissions", permissions)


@dataclass(frozen=True)
class StepRequirement:
    """An expected tool and certain exact literal values, in required order."""

    tool: str
    exact_inputs: Mapping = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not valid_name(self.tool):
            raise ValueError("Invalid required tool")
        object.__setattr__(self, "exact_inputs", _freeze(dict(self.exact_inputs)))


@dataclass(frozen=True)
class OutputRef:
    step: str
    output: str


@dataclass(frozen=True)
class Action:
    id: str
    tool: str
    inputs: Mapping = field(repr=False)

    def as_dict(self) -> dict:
        return {"id": self.id, "tool": self.tool, "inputs": _json_value(self.inputs)}


@dataclass(frozen=True)
class ValidatedPlan:
    actions: tuple[Action, ...]

    def as_dict(self) -> dict:
        """Return a detached mutable JSON view. The accepted plan stays immutable."""
        return {"actions": [action.as_dict() for action in self.actions]}


@dataclass(frozen=True)
class ByteMeasurements:
    instruction: int
    schema: int
    request: int


@dataclass(frozen=True)
class PreparedRequest:
    decision: Decision = field(repr=False)
    eligible_tools: tuple[str, ...]
    payload: bytes | None = field(repr=False)
    measurements: ByteMeasurements
    _issuer: object = field(repr=False, compare=False)
    _instruction: str = field(repr=False)
    _context: Context = field(repr=False)
    _tools: Mapping[str, ToolSpec] = field(repr=False)
    _requirements: tuple[StepRequirement, ...] | None = field(repr=False)

    @property
    def route(self) -> RouteKind:
        return self.decision.kind

    @property
    def local_candidate(self) -> str | bytes | None:
        return self.decision.candidate

    def as_request(self) -> dict | None:
        """Return the detached request for a caller-owned adapter, if a model is needed."""
        return json.loads(self.payload) if self.payload is not None else None


Policy = Callable[[Context, Action], bool]
SemanticValidator = Callable[[Context, str, ValidatedPlan], bool]

_REFERENCE_FIELDS = {"$from_step", "output"}
_ID_SHAPE = {"type": "string", "maxLength": 40, "pattern": "^[a-zA-Z][a-zA-Z0-9_]{0,39}$"}
_GUIDANCE = (
    "Return one JSON object. Use only eligible tools and preserve requested values and action order. "
    "A permitted reference must name an earlier action and one declared output."
)


def _action_schema(spec: ToolSpec) -> dict:
    inputs = {}
    for name, field_spec in spec.inputs.items():
        shape = field_spec.schema()
        if name in spec.reference_inputs:
            shape = {"anyOf": [shape, closed_object({key: dict(_ID_SHAPE) for key in _REFERENCE_FIELDS})]}
        inputs[name] = shape
    return closed_object({"id": dict(_ID_SHAPE), "tool": {"type": "string", "enum": [spec.name]},
                          "inputs": closed_object(inputs)})


def _callback_passes(callback, args: tuple, failure: str, path: tuple = ()) -> None:
    try:
        accepted = callback(*args)
    except Exception:
        raise PlanError(f"{failure}_error", path) from None
    if accepted is not True:
        raise PlanError(failure, path)


class PlannerKit:
    def __init__(
        self,
        registry: ToolRegistry,
        *,
        policy: Policy,
        router: Router | None = None,
        limits: Limits | None = None,
        semantics: SemanticValidator | None = None,
    ) -> None:
        if not isinstance(registry, ToolRegistry) or not callable(policy) or (
            semantics is not None and not callable(semantics)
        ):
            raise ValueError("A registry and host policy are required")
        self._registry = registry
        self._policy = policy
        self._router = Router() if router is None else router
        self._limits = Limits() if limits is None else limits
        self._semantics = semantics
        self._issuer = object()

    def prepare(
        self,
        instruction: str,
        *,
        context: Context,
        allowed_tools: Iterable[str],
        requirements: Iterable[StepRequirement] | None = None,
    ) -> PreparedRequest:
        if not isinstance(context, Context):
            raise PlanError("trusted_context_required")
        if type(instruction) is not str or not instruction.strip():
            raise PlanError("instruction_required")
        if len(instruction) > self._limits.max_instruction_bytes:
            raise PlanError("instruction_bytes")
        try:
            input_bytes = len(instruction.encode("utf-8"))
        except UnicodeError:
            raise PlanError("invalid_unicode") from None
        if input_bytes > self._limits.max_instruction_bytes:
            raise PlanError("instruction_bytes")
        specs = self._registry.subset(allowed_tools)
        names = tuple(spec.name for spec in specs)
        tools = MappingProxyType({spec.name: spec for spec in specs})
        expected = self._prepare_requirements(requirements, tools)
        decision = self._router.route(instruction, names)
        payload, schema_size = None, 0
        if decision.kind is RouteKind.MODEL:
            shapes = [_action_schema(spec) for spec in specs]
            count = len(expected) if expected is not None else self._limits.max_actions
            schema = closed_object({"actions": {"type": "array",
                                                "minItems": len(expected) if expected is not None else 1,
                                                "maxItems": count,
                                                "items": shapes[0] if len(shapes) == 1 else {"anyOf": shapes}}})
            capabilities = {
                spec.name: {"description": spec.description,
                            "outputs": {name: info.schema() for name, info in spec.outputs.items()}}
                for spec in specs
            }
            try:
                schema_size = len(canonical_json(schema))
                payload = canonical_json({"instruction": instruction, "guidance": _GUIDANCE,
                                          "response_schema": schema, "capabilities": capabilities})
            except (ValueError, UnicodeError):
                raise PlanError("invalid_request_metadata") from None
            if len(payload) > self._limits.max_request_bytes:
                raise PlanError("request_bytes")
        return PreparedRequest(
            decision, names, payload, ByteMeasurements(input_bytes, schema_size, len(payload or b"")),
            self._issuer, instruction, context, tools, expected,
        )

    def _prepare_requirements(self, requirements, tools):
        if requirements is None:
            return None
        expected = []
        for step in requirements:
            if (len(expected) >= self._limits.max_actions or not isinstance(step, StepRequirement)
                    or step.tool not in tools):
                raise PlanError("invalid_requirements")
            fields = tools[step.tool].inputs
            if not step.exact_inputs.keys() <= fields.keys():
                raise PlanError("invalid_requirements")
            try:
                for name, value in step.exact_inputs.items():
                    literal = _json_value(value)
                    fields[name].validate(literal, ())
                    canonical_json(literal)
            except (ValueError, UnicodeError, RecursionError):
                raise PlanError("invalid_requirements") from None
            expected.append(step)
        if not expected:
            raise PlanError("invalid_requirements")
        return tuple(expected)

    def validate(self, prepared: PreparedRequest, candidate: str | bytes | None = None) -> ValidatedPlan:
        if type(prepared) is not PreparedRequest or prepared._issuer is not self._issuer:
            raise PlanError("foreign_request")
        if prepared.route is RouteKind.LOCAL:
            if candidate is not None:
                raise PlanError("local_candidate_override")
            candidate = prepared.local_candidate
        elif prepared.route is not RouteKind.MODEL:
            raise PlanError("route_stopped")
        raw = decode_candidate(candidate, self._limits)
        if raw.keys() != {"actions"} or type(raw["actions"]) is not list:
            raise PlanError("invalid_plan")
        actions = raw["actions"]
        if not 0 < len(actions) <= self._limits.max_actions:
            raise PlanError("action_count", ("actions",))
        expected = prepared._requirements
        if expected is not None and len(expected) != len(actions):
            raise PlanError("required_action_count", ("actions",))

        validated = []
        earlier: dict[str, ToolSpec] = {}
        for index, raw_action in enumerate(actions):
            path = ("actions", index)
            action, spec = _validate_action(raw_action, prepared._tools, earlier, path)
            if expected is not None:
                _check_step_requirement(action, expected[index], path)
            validated.append(action)
            earlier[action.id] = spec
        plan = ValidatedPlan(tuple(validated))
        if self._semantics is not None:
            _callback_passes(self._semantics, (prepared._context, prepared._instruction, plan), "semantic_denied")
        for index, action in enumerate(plan.actions):
            _callback_passes(self._policy, (prepared._context, action), "authorization_denied", ("actions", index))
        return plan


def _check_step_requirement(action: Action, expected: StepRequirement, path: tuple) -> None:
    if action.tool != expected.tool:
        raise PlanError("required_tool_order", path)
    for name, value in expected.exact_inputs.items():
        actual = action.inputs[name]
        if type(actual) is OutputRef or canonical_json(_json_value(actual)) != canonical_json(_json_value(value)):
            raise PlanError("required_input_value", path + ("inputs", name))


def _validate_action(raw: dict, tools: Mapping[str, ToolSpec],
                     earlier: dict[str, ToolSpec], path: tuple) -> tuple[Action, ToolSpec]:
    if type(raw) is not dict or raw.keys() != {"id", "tool", "inputs"}:
        raise PlanError("invalid_action", path)
    action_id, name, values = raw["id"], raw["tool"], raw["inputs"]
    if not valid_name(action_id):
        raise PlanError("action_id", path)
    if action_id in earlier:
        raise PlanError("duplicate_action_id", path)
    if not valid_name(name) or name not in tools:
        raise PlanError("tool_not_allowed", path)
    spec = tools[name]
    if type(values) is not dict or values.keys() != spec.inputs.keys():
        raise PlanError("input_fields", path + ("inputs",))
    normalized = {}
    for key, declared in spec.inputs.items():
        value = values[key]
        field_path = path + ("inputs", key)
        if type(value) is dict and "$from_step" in value:
            if key not in spec.reference_inputs:
                raise PlanError("reference_not_allowed", field_path)
            normalized[key] = _validate_reference(value, declared, earlier, field_path)
        else:
            declared.validate(value, field_path)
            normalized[key] = _freeze(value)
    return Action(action_id, name, MappingProxyType(normalized)), spec


def _validate_reference(value, declared: Field, earlier: dict[str, ToolSpec], path: tuple) -> OutputRef:
    if value.keys() != _REFERENCE_FIELDS or not all(valid_name(value[key]) for key in _REFERENCE_FIELDS):
        raise PlanError("reference_shape", path)
    source, output = value["$from_step"], value["output"]
    if source not in earlier:
        raise PlanError("reference_order", path)
    field_spec = earlier[source].outputs.get(output)
    if field_spec is None:
        raise PlanError("reference_output", path)
    if not declared.accepts(field_spec):
        raise PlanError("reference_type", path)
    return OutputRef(source, output)
