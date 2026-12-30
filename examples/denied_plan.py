"""A valid JSON shape is still rejected if host ownership policy denies it."""
from plannerkit import Context, Field, PlanError, PlannerKit, ToolRegistry, ToolSpec

fixtures = {"lab-notebook": "alpha", "other-notebook": "beta"}
kit = PlannerKit(
    ToolRegistry([ToolSpec("read_note", {"id": Field("string", maximum=64)})]),
    policy=lambda context, action: fixtures.get(action.inputs["id"]) == context.tenant,
)
request = kit.prepare("Read the selected note.", context=Context("reader", "alpha"), allowed_tools=["read_note"])
try:
    kit.validate(request, '{"actions":[{"id":"a","tool":"read_note","inputs":{"id":"other-notebook"}}]}')
except PlanError as error:
    assert error.code == "authorization_denied"
    print(error.as_dict())
else:
    raise AssertionError("A cross-tenant reference was accepted")
