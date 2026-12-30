"""Conservative routing through application-supplied, whole-request rules."""
from collections.abc import Callable
from dataclasses import dataclass, field, field
from enum import Enum

from .errors import PlanError


class RouteKind(str, Enum):
    MODEL = "model"
    LOCAL = "local"
    CLARIFY = "clarify"
    REJECT = "reject"


@dataclass(frozen=True)
class Decision:
    kind: RouteKind
    candidate: str | bytes | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.kind, RouteKind):
            raise ValueError("Unknown route kind")
        if self.kind is RouteKind.LOCAL:
            if type(self.candidate) not in {str, bytes}:
                raise ValueError("Local routes require a JSON candidate")
        elif self.candidate is not None:
            raise ValueError("This route cannot carry a candidate")


Rule = Callable[[str, tuple[str, ...]], Decision | None]


@dataclass(frozen=True)
class Router:
    """Rules receive the complete original instruction and sorted eligible tool names."""

    rules: tuple[Rule, ...] = ()

    def __post_init__(self) -> None:
        rules = tuple(self.rules)
        if len(rules) > 64 or any(not callable(rule) for rule in rules):
            raise ValueError("Invalid deterministic rules")
        object.__setattr__(self, "rules", rules)

    def route(self, instruction: str, eligible: tuple[str, ...]) -> Decision:
        if not eligible:
            return Decision(RouteKind.REJECT)
        decisions = []
        for rule in self.rules:
            try:
                decision = rule(instruction, eligible)
            except Exception:
                raise PlanError("routing_rule_failed") from None
            if decision is not None:
                if type(decision) is not Decision:
                    raise PlanError("routing_rule_failed")
                decisions.append(decision)
        if any(decision.kind is RouteKind.REJECT for decision in decisions):
            return Decision(RouteKind.REJECT)
        if len(decisions) > 1:
            return Decision(RouteKind.CLARIFY)
        return decisions[0] if decisions else Decision(RouteKind.MODEL)
