
# PlannerKit

PlannerKit prepares compact action schemas and validates untrusted JSON plans against a host-owned tool catalog. It runs offline, uses only the Python standard library at runtime and works without a model through deterministic rules. You choose how to obtain any model response and how to execute an accepted plan.

## Installation

PlannerKit v0.1 targets Python 3.12 and 3.13. The package metadata requires Python 3.12 or newer. Install the reviewed wheel from the standalone project's `dist/` directory. The installation fetches no runtime dependencies.

```sh
python -m pip install --no-index --no-deps dist/nerv_plannerkit-0.1.0-py3-none-any.whl
```

If you have the source archive instead of a wheel, a local setuptools build backend (version 77 or newer) is required:

```sh
python -m pip wheel --no-index --no-deps --no-build-isolation dist/nerv_plannerkit-0.1.0.tar.gz --wheel-dir dist
```

The package name is `nerv-plannerkit` and the Python import is `plannerkit`. These commands use local artifacts.

## Quickstart

```python
from plannerkit import Context, Field, PlannerKit, StepRequirement, ToolRegistry, ToolSpec

catalog = ToolRegistry([ToolSpec("read_counter", {"label": Field("string", maximum=32)})])
kit = PlannerKit(catalog, policy=lambda ctx, action: "counter:read" in ctx.permissions)

prepared = kit.prepare(
    "Read the blue counter.",
    context=Context("operator", "demo", frozenset({"counter:read"})),
    allowed_tools=["read_counter"],
    requirements=[StepRequirement("read_counter", {"label": "blue"})],
)
# In this offline example, the caller supplies a known candidate.
candidate = '{"actions":[{"id":"a","tool":"read_counter","inputs":{"label":"blue"}}]}'
plan = kit.validate(prepared, candidate)
print(plan.as_dict())
```

`prepared.as_request()` gives a provider-independent dict with the instruction, compact schema and eligible tool descriptions. Pass it to an adapter you control if the route is `model`. For a `local` route, call `kit.validate(prepared)` to validate the candidate chosen by the deterministic rule. A `clarify` or `reject` route supplies no request payload.

## Runnable examples

```sh
python examples/deterministic_route.py
python examples/typed_dependencies.py
python examples/denied_plan.py
```

## Execution boundary

An accepted plan contains immutable steps and named output references. Recheck the authenticated actor, resource ownership and actual tool result types in your host before dispatching. Read the [API](docs/api.md), [schema subset](docs/schema-subset.md) and [security boundary](docs/security.md) before integration. See [contributing](CONTRIBUTING.md) for the local verification workflow.

For changes in this release, see the [changelog](CHANGELOG.md). For responsible disclosure, see [security reporting](SECURITY.md).

## License

Copyright 2026 Elanthamizh S. Released under the [Apache License, Version 2.0](LICENSE).
