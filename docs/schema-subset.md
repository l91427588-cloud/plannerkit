
# Schema subset and limits

A plan is a closed object with `actions`. Each action is a closed object with `id`, `tool` and `inputs`. IDs, tool names and named slots use up to 40 ASCII letters, digits or underscores and start with a letter. JSON keys cannot repeat. The generated response schema advertises each eligible tool with its own input schema.

Fields support string, integer, finite number, boolean, null, array and closed object. Strings and arrays have bounded lengths. A string may restrict values to an enum. Object fields are all required. Arrays describe one item field. The public API generates schema from declarations without consuming arbitrary JSON Schema, external references or user-provided regexes.

A reference has exactly `{"$from_step":"earlier_id","output":"named_output"}` and is allowed only on a declared input. It must point backward to an output declared by that tool with a compatible field type. Integer output can feed a number input. Booleans have their own type. String and array bounds and nested types are checked conservatively. Actual results still need validation after execution.

Defaults include 16,384 candidate bytes, 4,096 instruction bytes, 65,536 request bytes, 8 actions, 24 nesting levels and 2,048 JSON nodes. Host-configured limits have hard ceilings. References, full action count, tool permissions and semantic rules are checked locally even if a provider advertises native schema validation.
