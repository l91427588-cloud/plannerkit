"""Offline contract tests for the public library."""
from dataclasses import FrozenInstanceError
import json
import unittest

from plannerkit import (
    Context, Decision, Field, Limits, OutputRef, PlanError, PlannerKit, RouteKind, Router,
    StepRequirement, ToolRegistry, ToolSpec,
)


def action(step="start", tool="read", **inputs):
    return {"id": step, "tool": tool, "inputs": inputs}


def packet(*actions):
    return json.dumps({"actions": actions})


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.registry = ToolRegistry([
            ToolSpec("read", {"key": Field("string", maximum=12)}, {"count": Field("integer")}),
            ToolSpec("format", {"value": Field("number")}, reference_inputs=frozenset({"value"})),
            ToolSpec("hidden", {"secret_label": Field("string")}),
        ])
        self.context = Context("opaque-actor", "opaque-tenant", frozenset({"read"}))
        self.kit = PlannerKit(self.registry, policy=lambda ctx, step: ctx is self.context)

    def prepare(self, kit=None, **kwargs):
        return (kit or self.kit).prepare("Read the café count.", context=self.context,
                                        allowed_tools=("read", "format"), **kwargs)

    def expect_error(self, code, function, *args):
        with self.assertRaises(PlanError) as caught:
            function(*args)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_schema_scope_and_measurements(self):
        request = self.prepare()
        rendered = request.payload.decode()
        self.assertIn("café", rendered)
        self.assertNotIn("hidden", rendered)
        self.assertNotIn("secret_label", rendered)
        self.assertNotIn("opaque", rendered)
        self.assertEqual(request.measurements.instruction, len("Read the café count.".encode()))
        self.assertEqual(request.measurements.request, len(request.payload))
        request.as_request()["capabilities"].clear()
        self.assertEqual(request.eligible_tools, ("format", "read"))
        self.assertEqual(set(request.as_request()["capabilities"]), {"format", "read"})

    def test_closed_schema_and_order_are_deterministic(self):
        other = self.kit.prepare("Read the café count.", context=self.context, allowed_tools=("format", "read"))
        request = self.prepare()
        self.assertEqual(request.payload, other.payload)
        schema = request.as_request()["response_schema"]
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["properties"]["actions"]["minItems"], 1)

    def test_typed_reference_and_immutability(self):
        reference = {"$from_step": "start", "output": "count"}
        plan = self.kit.validate(self.prepare(), packet(action(key="blue"), action("end", "format", value=reference)))
        ref = plan.actions[1].inputs["value"]
        self.assertEqual(ref, OutputRef("start", "count"))
        with self.assertRaises(FrozenInstanceError):
            ref.output = "other"
        with self.assertRaises(TypeError):
            plan.actions[0].inputs["key"] = "other"
        detached = plan.as_dict()
        detached["actions"][0]["inputs"]["key"] = "changed"
        self.assertEqual(plan.actions[0].inputs["key"], "blue")

    def test_tool_specs_snapshot_caller_owned_fields(self):
        inputs = {"key": Field("string")}
        spec = ToolSpec("lookup", inputs)
        inputs["other"] = Field("string")
        self.assertEqual(set(spec.inputs), {"key"})
        with self.assertRaises(TypeError):
            spec.inputs["key"] = Field("integer")

    def test_known_local_route_cannot_be_overwritten(self):
        route = Router((lambda text, _: Decision(RouteKind.LOCAL, packet(action(key="blue")))
                        if text == "Read the café count." else None,))
        kit = PlannerKit(self.registry, router=route, policy=lambda *_: True)
        request = self.prepare(kit)
        self.assertIsNone(request.payload)
        self.assertEqual(kit.validate(request).actions[0].inputs["key"], "blue")
        self.expect_error("local_candidate_override", kit.validate, request, packet(action(key="red")))

    def test_multiple_matches_and_explicit_rejection(self):
        match = lambda *_: Decision(RouteKind.LOCAL, packet(action(key="blue")))
        for rules, expected in [
            ((match, match), RouteKind.CLARIFY),
            ((match, lambda *_: Decision(RouteKind.REJECT)), RouteKind.REJECT),
        ]:
            with self.subTest(expected=expected):
                kit = PlannerKit(self.registry, router=Router(rules), policy=lambda *_: True)
                request = self.prepare(kit)
                self.assertIs(request.route, expected)
                self.expect_error("route_stopped", kit.validate, request, packet(action(key="blue")))

    def test_rule_does_not_accept_partial_match(self):
        def whole(text, _):
            return Decision(RouteKind.LOCAL, packet(action(key="blue"))) if text == "Count blue." else None
        kit = PlannerKit(self.registry, policy=lambda *_: True, router=Router((whole,)))
        result = kit.prepare("Count blue. Then send it.", context=self.context, allowed_tools=("read",))
        self.assertIs(result.route, RouteKind.MODEL)

    def test_closed_routes_get_no_wire_payload(self):
        request = self.kit.prepare("Read", context=self.context, allowed_tools=())
        self.assertIs(request.route, RouteKind.REJECT)
        self.assertIsNone(request.as_request())
        self.expect_error("route_stopped", self.kit.validate, request, packet(action(key="blue")))

    def test_cross_instance_prepared_request_denied(self):
        another = PlannerKit(self.registry, policy=lambda *_: True)
        self.expect_error("foreign_request", another.validate, self.prepare(), packet(action(key="blue")))

    def test_required_values_and_order(self):
        request = self.prepare(requirements=[StepRequirement("read", {"key": "blue"}), StepRequirement("format")])
        self.expect_error("required_action_count", self.kit.validate, request, packet(action(key="blue")))
        self.expect_error("required_tool_order", self.kit.validate, request,
                          packet(action("start", "format", value=1), action("end", key="blue")))
        self.expect_error("required_input_value", self.kit.validate, request,
                          packet(action(key="red"), action("end", "format", value=1)))

    def test_host_semantics_and_cross_tenant_policy(self):
        allowed = {"blue": "opaque-tenant", "green": "foreign-tenant"}
        kit = PlannerKit(self.registry, policy=lambda ctx, step: allowed.get(step.inputs["key"]) == ctx.tenant,
                         semantics=lambda ctx, request, plan: plan.actions[0].inputs["key"] != "filtered")
        req = self.prepare(kit)
        self.expect_error("authorization_denied", kit.validate, req, packet(action(key="green")))
        self.expect_error("semantic_denied", kit.validate, req, packet(action(key="filtered")))
        self.assertEqual(kit.validate(req, packet(action(key="blue"))).actions[0].tool, "read")

    def test_policy_must_explicitly_allow_local_and_model(self):
        for result in (False, None, 1, "yes"):
            kit = PlannerKit(self.registry, policy=lambda *_, result=result: result,
                             router=Router((lambda *_: Decision(RouteKind.LOCAL, packet(action(key="blue"))),)))
            self.expect_error("authorization_denied", kit.validate, self.prepare(kit))
        with self.assertRaises(ValueError):
            PlannerKit(self.registry, policy=None)

    def test_untrusted_exception_text_is_redacted(self):
        def policy(*_):
            raise RuntimeError("fixture private payload")
        kit = PlannerKit(self.registry, policy=policy)
        error = self.expect_error("authorization_denied_error", kit.validate, self.prepare(kit), packet(action(key="blue")))
        self.assertNotIn("fixture private payload", str(error))
        self.assertTrue(error.__suppress_context__)

    def test_invalid_later_action_denies_entire_plan_before_policy(self):
        calls = []
        kit = PlannerKit(self.registry, policy=lambda ctx, act: calls.append(act.id) or True)
        self.expect_error("tool_not_allowed", kit.validate, self.prepare(kit),
                          packet(action(key="blue"), action("end", "hidden", secret_label="x")))
        self.assertEqual(calls, [])

    def test_policy_denies_later_action(self):
        checked = []
        kit = PlannerKit(self.registry, policy=lambda ctx, act: checked.append(act.id) or act.id != "end")
        error = self.expect_error("authorization_denied", kit.validate, self.prepare(kit),
                                  packet(action(key="blue"), action("end", "format", value=1)))
        self.assertEqual(checked, ["start", "end"])
        self.assertEqual(error.path, ("actions", 1))

    def test_visible_byte_limits(self):
        kit = PlannerKit(self.registry, policy=lambda *_: True, limits=Limits(max_request_bytes=50))
        self.expect_error("request_bytes", self.prepare, kit)
        kit = PlannerKit(self.registry, policy=lambda *_: True, limits=Limits(max_instruction_bytes=20))
        with self.assertRaises(PlanError) as error:
            kit.prepare("é" * 11, context=self.context, allowed_tools=("read",))
        self.assertEqual(error.exception.code, "instruction_bytes")


if __name__ == "__main__":
    unittest.main()
