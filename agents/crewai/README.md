# CrewAI benchmark agent

CrewAI handles one conversation per worker using GPT-5.2 with reasoning set
to none. It binds the shared reference prompts and canonical tool schemas
for each decision, keeps native tool calls and results in conversation
history, and exposes the actual tracker events to the evaluator.

Use the CrewAI SDK pins with a compatible worker environment. Run the
reference policy and the Rasa evaluator in their respective pinned
environments. `policy_bridge.py` supports a policy process using
`agents.shared_policy.ReferencePolicy` with the reference knowledge
index and billing MCP tools. The launcher supplies an owned exchange
and cleanup for that process.

`evaluate_crewai_attempt` checks the 31 frozen scenarios and the shared
evaluator configuration. Its admission context validates the exact release
and atomically reserves the attempt before opening the worker and its
model routes. The evaluator uses the shared simulator and judge and the
CrewAI engine registration. The receipt records the adapter commit,
scenario, original attempt and evaluator artifact hash.

The provider-free qualification exercises the unchanged order-address
scenario with scripted completions, the real order tools, reference
knowledge excerpts and the CrewAI evaluator-facing tracker.

```sh
python -B -m agents.crewai.qualify --policy-python /absolute/path/to/policy/python
```

Run the SDK command from the comparison checkout. The policy interpreter
uses the pinned LangGraph dependencies. The diagnostic does not record
benchmark scores. Admitted runs use the stock result format under
`results/crewai/<timestamp>/`.

The stock launcher can serve `crewai_stock_app(open_admitted_sender,
usage_payload)` from `service.py` on one loopback endpoint. The application
keeps one worker, policy and gateway binding per stock evaluator sender.
The launcher supplies an async admission context that opens an exact
`SenderBinding` and holds its resources until the worker closes. Wrap
the unchanged scorer in `native_engine_registration("crewai")` in the
separate evaluator process.
