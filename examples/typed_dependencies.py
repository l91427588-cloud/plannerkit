"""Replay a synthetic provider reply using a typed dependency and an exact constraint."""
from plannerkit import Context, Field, OutputRef, PlannerKit, StepRequirement, ToolRegistry, ToolSpec

registry = ToolRegistry([
    ToolSpec("read_counter", {"label": Field("string", maximum=32)}, {"total": Field("integer")}),
    ToolSpec("format_total", {"value": Field("number")}, reference_inputs=frozenset({"value"})),
])
kit = PlannerKit(registry, policy=lambda context, action: context.tenant == "demo")
request = kit.prepare(
    "Read counter for blue, then format its total.",
    context=Context("viewer", "demo"),
    allowed_tools=registry.names,
    requirements=[StepRequirement("read_counter", {"label": "blue"}), StepRequirement("format_total")],
)
# In an application a caller-owned adapter may consume request.as_request().
candidate = """{"actions":[
  {"id":"read","tool":"read_counter","inputs":{"label":"blue"}},
  {"id":"display","tool":"format_total","inputs":{"value":{"$from_step":"read","output":"total"}}}
]}"""
plan = kit.validate(request, candidate)
assert plan.actions[1].inputs["value"] == OutputRef("read", "total")
print(plan.as_dict())
print("UTF-8 request bytes", request.measurements.request)
