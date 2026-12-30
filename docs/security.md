
# Trust and security

Treat model text, documents and tool outputs as untrusted data. Have the host establish the actor and tenant and choose permitted capability names. Give the planner only the current, necessary instruction. Keep tokens, credentials, identity records and sensitive data out of tool descriptions, prompt fields, output examples and diagnostics.

The package performs no network operations, model dispatch, tool execution, filesystem resolution, credential management or authorization lookup on its own. Your adapter decides whether to incur provider cost and how to enforce its own retries, time bounds and billing constraints. Byte measurements cannot guarantee billed token bounds. Application hooks execute as trusted Python code and need their own review. Plain-language routing rules and schema validation do not provide blanket resistance to prompt injection. Review how requirements are established, how resource claims are checked, and what data may enter the instruction.

A successful result means the entire plan passed the declared schema, dependency, semantic and policy checks. Resolve references only from completed approved actions. Revalidate the actual value and resource ownership immediately before dispatch. Prompt user approval for sensitive effects as appropriate. The library cannot resolve revoked authorization while a plan waits, prove connector access, undo effects or validate an execution it never performs.

Use sanitized error codes and structural paths in logs. Keep raw candidate payloads, prepared prompts, decision bodies and host identity out of production logging. For security reporting see [SECURITY.md](../SECURITY.md).
