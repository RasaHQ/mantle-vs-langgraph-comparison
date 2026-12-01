# Deep Agents

Deep Agents runs the benchmark's text conversations using GPT-5.2 with reasoning effort `none`. The native SDK maintains one in-memory thread per conversation and executes sequential tool callbacks against the shared reference policy. The model sees the active skill's tool schemas. The worker reports `deepagents` as its engine identifier.

The benchmark controller provides the stock configuration, shared mock MCP tools and knowledge index, evaluator HTTP transport, admission callback, and engine usage accounting. A lane must have an explicit release and the run's spend controls before a conversation starts. The stock harness owns the simulator and judge. The controller uses the shared `native_engine_registration("deepagents")` adapter in the evaluator process and records that adapter's exact revision in the result.

Use a dedicated CPython 3.12.13 environment with `requirements/deepagents.lock.txt`. From the repo root, the controller can import `stock_deepagents_app` from `agents.deepagents.session`. Run the offline native sample with:

```sh
PYTHONPATH="$PWD:$PWD/agents/langgraph_native" \
  python -m pytest -q -p no:cacheprovider agents/deepagents/test_session.py
```

The sample exercises billing, order status, damaged-card routing, and SIM consent with scripted model replies. Its measurements are for qualification.

For the stock evaluator, start `python -m agents.deepagents.server --listener-fd FD`
with an already listening IPv4 loopback socket. Send one JSON line on stdin
with `agent`, `retrieval`, and `mcp` objects, each containing its own `port`
and `capability`, plus the admitted `max_conversations`. The worker reports
readiness on stdout and shuts down on stdin EOF. At parallelism 15 each
stock evaluator sender gets its own session, tracker, and checkpoint.
