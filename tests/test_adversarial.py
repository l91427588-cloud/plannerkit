import json
import unittest

from plannerkit import Context, Field, Limits, PlanError, PlannerKit, ToolRegistry, ToolSpec


class AdversarialTests(unittest.TestCase):
    def prepare(self, limits=Limits()):
        catalog = ToolRegistry([
            ToolSpec("source", {}, {"table": Field("array", item=Field("string")),
                                     "value": Field("integer"), "text": Field("string")}),
            ToolSpec("sink", {"value": Field("integer")}, reference_inputs=frozenset({"value"})),
            ToolSpec("fixed", {"value": Field("integer")}),
            ToolSpec("label", {"value": Field("string", maximum=30)}),
        ])
        engine = PlannerKit(catalog, policy=lambda *_: True, limits=limits)
        return engine, engine.prepare("Read the sample.", context=Context("synthetic", "test"),
                                      allowed_tools=catalog.names)

    def check_rejected(self, raw, code, limits=Limits()):
        engine, request = self.prepare(limits)
        with self.assertRaises(PlanError) as caught:
            engine.validate(request, raw)
        self.assertEqual(caught.exception.code, code)

    def test_invalid_json_and_hidden_framing(self):
        for payload, code in [
            ("{", "invalid_json"),
            ('{"actions": [], "actions": []}', "duplicate_json_key"),
            ('{"actions": [], "a":{"k":1,"k":1}}', "duplicate_json_key"),
            ('{"x": NaN}', "nonfinite_number"),
            ('{"x": 1e10000}', "nonfinite_number"),
            ('{"x": -Infinity}', "nonfinite_number"),
            ('{"x":' + '9' * 129 + '}', "numeric_limit"),
            (b'{"x":"\xff"}', "invalid_unicode"),
            (r'{"x":"\ud800"}', "invalid_unicode"),
            (r'{"\udc00":1}', "invalid_unicode"),
            ('{"actions":[]}{"actions":[]}', "invalid_json"),
            ("format follows " + '{"actions":[]}', "invalid_json"),
            ("\ufeff{}", "invalid_json"),
            ("[]", "candidate_object_required"),
            (None, "candidate_type"),
        ]:
            with self.subTest(code=code):
                self.check_rejected(payload, code)

    def test_predecode_depth_and_size_and_postdecode_nodes(self):
        self.check_rejected("[" * 12 + "]" * 12, "depth_limit", Limits(max_depth=8))
        self.check_rejected("é" * 20, "candidate_bytes", Limits(max_candidate_bytes=26))
        self.check_rejected('{"x": [0,1,2,3,4,5]}', "node_limit", Limits(max_nodes=5))

    def test_braces_in_quoted_text_are_data(self):
        engine, request = self.prepare(Limits(max_depth=4))
        value = 'literal [{{}}"\\]'
        candidate = json.dumps({"actions": [{"id": "a", "tool": "label", "inputs": {"value": value}}]})
        self.assertEqual(engine.validate(request, candidate).actions[0].inputs["value"], value)

    def test_invalid_reference_shapes_and_types(self):
        source = {"id": "s", "tool": "source", "inputs": {}}
        for ref, code in [
            ({"$from_step": "a", "output": "value"}, "reference_order"),
            ({"$from_step": "missing", "output": "value"}, "reference_order"),
            ({"$from_step": "s", "output": "missing"}, "reference_output"),
            ({"$from_step": "s", "output": "text"}, "reference_type"),
            ({"$from_step": "s", "output": "table"}, "reference_type"),
            ({"$from_step": "s", "output": "value", "actor": "foreign"}, "reference_shape"),
            ({"$from_step": "s", "output": ["value"]}, "reference_shape"),
            ({"$from_step": "s", "output": "value.__class__"}, "reference_shape"),
        ]:
            with self.subTest(code=code):
                action = {"id": "a", "tool": "sink", "inputs": {"value": ref}}
                self.check_rejected(json.dumps({"actions": [source, action]}), code)
        self.check_rejected(json.dumps({"actions": [
            {"id": "a", "tool": "sink", "inputs": {"value": {"$from_step": "s", "output": "value"}}},
            source,
        ]}), "reference_order")

    def test_duplicates_unknown_fields_and_identity_spoof(self):
        for actions, code in [
            ([{"id": "s", "tool": "source", "inputs": {}}, {"id": "s", "tool": "source", "inputs": {}}],
             "duplicate_action_id"),
            ([{"id": "x", "tool": "source", "inputs": {}, "tenant": "fake"}], "invalid_action"),
            ([{"id": "x", "tool": "source", "inputs": {"actor": "fake"}}], "input_fields"),
            ([{"id": "x", "tool": "__import__", "inputs": {}}], "tool_not_allowed"),
            ([{"id": "x", "tool": "sink", "inputs": {"value": True}}], "field_value"),
            ([{"id": "x", "tool": "sink", "inputs": {"value": "12"}}], "field_value"),
            ([{"id": "x", "tool": "fixed", "inputs": {"value": {"$from_step": "s", "output": "value"}}}],
             "reference_not_allowed"),
            ([], "action_count"),
        ]:
            with self.subTest(code=code):
                self.check_rejected(json.dumps({"actions": actions}), code)

    def test_constituent_output_bounds_are_typed(self):
        self.assertTrue(Field("number").accepts(Field("integer")))
        self.assertFalse(Field("integer").accepts(Field("number")))
        self.assertFalse(Field("integer").accepts(Field("boolean")))
        self.assertFalse(Field("string", maximum=3).accepts(Field("string", maximum=4)))
        self.assertTrue(Field("string", choices=("on", "off")).accepts(Field("string", choices=("on",))))
        self.assertFalse(Field("string", choices=("on",)).accepts(Field("string")))
        self.assertFalse(Field("array", item=Field("integer")).accepts(Field("array", item=Field("boolean"))))

    def test_no_partial_plan_for_unknown_capability(self):
        engine, _ = self.prepare()
        with self.assertRaises(PlanError) as caught:
            engine.prepare("Read", context=Context("actor", "tenant"), allowed_tools=("source", "missing"))
        self.assertEqual(caught.exception.code, "unknown_capability")


if __name__ == "__main__":
    unittest.main()
