
# PlannerKit API

## Describe capabilities

`Field(kind, maximum=None, choices=(), fields={}, item=None)` declares a value. `ToolSpec(name, inputs, outputs, reference_inputs, description)` is a declarative capability with no executor. Inputs and outputs map short names to fields. Setting `reference_inputs` enables an earlier-step reference on those named top-level inputs. A tool may have no inputs or outputs. `ToolRegistry(specs)` copies declaration mappings into an immutable catalog and rejects duplicate names.

## Prepare

Create `PlannerKit(registry, policy=..., router=..., limits=..., semantics=...)`. The authorization policy is required. Call `prepare(instruction, context=..., allowed_tools=..., requirements=...)`. Context is a host-authenticated actor, tenant and permission set. The caller explicitly supplies the eligible tool names. Unknown names fail. The request contains only the selected tool descriptions and schemas, the current instruction and short guidance. It excludes Context and callbacks.

`Router(rules)` calls each rule with the complete instruction and a sorted tuple of eligible names. Rules return `Decision(RouteKind.LOCAL, json_candidate)`, `CLARIFY`, `REJECT`, `MODEL` or `None`. Return a local candidate only for a complete, understood request. An explicit rejection takes precedence. Multiple matches ask for clarification. No match with an eligible catalog allows a model request. An empty catalog rejects. Keep rules deterministic and free of side effects.

`request.measurements` reports UTF-8 bytes for the instruction, schema and full model request. Local, clarification and rejection routes have no outbound payload. The counts cover PlannerKit's serialization. Hosted model framing, tokenization and billing belong to the calling adapter.

## Validate

Call `validate(prepared, candidate)` with one complete UTF-8 JSON object as bytes or text. Reject provider refusals, truncation and ambiguous transport outcomes before passing content to the library. For a local route omit the candidate. Prepared requests are in-process objects belonging to the originating kit. Keep them server-side.

If supplied, ordered `StepRequirement` entries require the exact number and order of tool calls and the stated literal input values. JSON scalar types remain distinct. A reference cannot stand in for an exact literal. The optional `semantics(context, instruction, plan)` hook can check application meaning across the plan. The required `policy(context, action)` hook then approves every validated action. Each hook must return the Boolean `True` to allow the operation. Exceptions become redacted errors. Hooks may run during attempts that ultimately fail. Keep them free of side effects.

Successful validation returns a `ValidatedPlan` with a tuple of `Action` objects. Input mappings and nested values are immutable, with references represented by `OutputRef(step, output)`. `as_dict()` returns a detached JSON-shaped copy. A plan is evidence of validation against a specific request. Your executor must verify actual output contracts, resolve only permitted earlier results and reauthorize resources and effects at execution time.

`PlanError` provides a stable `code` and a structural `path`. Using `as_dict()` avoids exposing model values or host exceptions. The main rejection categories include input and depth limits, unknown tools, invalid references, unmet requirements, semantic denial and authorization denial.
