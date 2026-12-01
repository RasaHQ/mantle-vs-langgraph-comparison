# Strands text benchmark agent

The Strands Agents SDK runs GPT-5.2 through the Responses stream with reasoning
effort set to none and state kept in the process. Its sequential tool executor
uses the shared reference policy, stock mock MCP tools and reference knowledge
index. The evaluator runs the frozen simulator, judge and scenarios.

Sync a Python 3.11 worker environment from `requirements/strands.lock.txt`.
The worker uses the comparison root and `agents/langgraph_native` on
`PYTHONPATH`. Provide a verified tokenizer cache with the stock
`cl100k_base` and `o200k_base` tables before offline execution.

The controller launches `agents.strands.worker` with an inherited loopback
listener, separate admitted agent and retrieval bindings on stdin and an
owned scratch directory. Closing stdin shuts the worker down. Each worker
serves one evaluator conversation. The evaluator entry point is
`agents.strands.evaluate.evaluate_attempt`. Its admission context verifies
release and obtains a shared atomic reservation before starting the worker.
The controller manages the comparison's aggregate concurrency and separate
simulator and judge bindings. The result sidecar binds scorer registration
and scenario hashes without modifying the original scorer artifact.

For the stock suite, add `--stock-suite` to the same start command. The binding
also includes `mcp_port` and `mcp_token` for the stock launcher's mock MCP
listener. One Strands listener serves up to 93 independent conversations.
The stock evaluator schedules 15 at a time. Shutdown writes
`strands-native-receipt.json` in the fresh private scratch directory and
reports the receipt name on stdout.
