# Shared reference policy

Native benchmark agents can import `ReferencePolicy` and `PolicyBinding`
from `agents.shared_policy`. Add `agents/langgraph_native` and the repo root
to `PYTHONPATH` so the reference domain modules are available.

Create one policy per conversation with the reference agent configuration,
policy knowledge index, billing MCP tools, consent classifier and tracker
observers. A native adapter starts the policy, calls `begin(text)` per user
turn, and obtains the prompt, context and visible tools from `binding()`.
Dispatch each actual native tool invocation with `call_tool(name, arguments,
call_id)`. After validating the SDK's result, call `advance()` to enter the
next specialist or ask the customer a pending question. If `begin` returns
a resumed tool ID and content, use them to complete that invocation in
the native conversation history.

The package uses the reference domain operations, responses and tool
schemas. Model invocation, native tool identity, conversation transport
and usage are responsibilities of the adapter.
