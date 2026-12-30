"""A known whole instruction can become a validated plan without a model."""
from plannerkit import Context, Decision, Field, PlannerKit, RouteKind, Router, ToolRegistry, ToolSpec


def rule(text, eligible):
    if text.strip() == "List active beacons" and "list_beacons" in eligible:
        return Decision(RouteKind.LOCAL, '{"actions":[{"id":"a","tool":"list_beacons","inputs":{"active":true}}]}')


kit = PlannerKit(ToolRegistry([ToolSpec("list_beacons", {"active": Field("boolean")})]),
                 router=Router((rule,)), policy=lambda context, action: "read" in context.permissions)
request = kit.prepare("List active beacons", context=Context("operator", "lab", frozenset({"read"})),
                      allowed_tools=["list_beacons"])
assert request.route is RouteKind.LOCAL and request.payload is None
print(kit.validate(request).as_dict())
