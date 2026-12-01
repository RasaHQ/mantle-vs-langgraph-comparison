# Plain LangChain text agent

The adapter runs the shared reference policy and stock mock tools with
LangChain's native GPT-5.2 model and tool calls. It explicitly requests
reasoning effort `none` and permits 80 main-loop model steps per user turn.
The policy uses the existing reference agent
configuration and knowledge corpus.

Use the pinned SDK environment with the repository root and
`agents/langgraph_native` on `PYTHONPATH`. The lane owner supplies the
loopback model gateway, authenticated mock MCP tools, reference knowledge
index and usage callbacks. `langchain_lane.create_lane` returns an HTTP app
for one sender. The app reports the `langchain` engine and native tracker
events.

The separate evaluator process uses the pinned Rasa environment and engine
registration from `e7772dc54fce272cfb13128fd6ef50967960a8fb`.
`evaluate.evaluate_langchain_attempt` verifies the frozen input files
and registration source. It requires an owner-supplied admission function
that validates explicit release and reserves the attempt through the shared
budget before returning the worker route and evaluator bindings. The
evaluator uses the stock simulator, judge and artifact writer.

The provider-free control uses scripted model and embedding responses and
the shared mock MCP server. Set `RASA_LANGCHAIN_FIXTURE_CHUNKS` to the
frozen reference export and run

```sh
PYTHONPATH=agents/langgraph_native:. python -B -m unittest agents.langchain.test_lane
```

The four samples exercise billing, order status, card replacement consent
and interrupted SIM replacement. These controls produce no comparison
scores.

The stock launcher starts the worker with

```sh
python -m agents.langchain.worker --listener-fd FD
```

The planner supplies the inherited IPv4 loopback listener and one JSON line
on stdin with separate agent, retrieval and MCP ports and capabilities.
The binding keys are `gateway_port`, `capability`, `retrieval_port`,
`retrieval_key`, `mcp_port`, `mcp_token`, `scratch` and
`tokenizer_cache`. The last two identify absolute owned directories. The
worker emits a readiness record on stdout and stops on stdin EOF. It
creates separate native policy and usage state for each stock sender.
The launcher controls the cohort concurrency and the evaluator process
opens `native_engine_registration("langchain")` around the stock evaluator.
