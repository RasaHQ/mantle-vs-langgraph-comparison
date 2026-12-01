# Pipecat text benchmark agent

The Pipecat worker uses the shared reference policy, MCP tools and knowledge
index. Its text pipeline uses GPT-5.2 Responses with reasoning set to none.
Each evaluator-facing worker owns one conversation. It projects native
function calls and committed policy state into the evaluator tracker, and
exposes cache-aware engine usage in the reference format.

The evaluation entry point in `evaluate.py` verifies the 31 stock scenario
files and evaluator configuration at `60a2eac`. It uses the same Rasa
simulator, criteria, judge and assertion implementations. The shared engine
registration selects the compatible tracker vocabulary. The worker reports
`pipecat` as its engine, and the attempt receipt records that label and the
hash of the original scored artifact.

The caller supplies admission for each scenario and attempt. Admission
validates the release and reserves the attempt in the shared atomic budget.
It binds the worker, model, retrieval, simulator and judge to their owned
routes. The benchmark uses three attempts per scenario and the caller owns
the reference concurrency limit of 15.

## Offline check

Use separate Python 3.11 environments installed from
`requirements/pipecat.lock.txt` and `requirements/rasa.lock.txt`.

```sh
env -i PATH=/usr/bin:/bin LITELLM_LOCAL_MODEL_COST_MAP=True \
  PYTHONPATH="$PWD:$PWD/agents/langgraph_native" PYTHONDONTWRITEBYTECODE=1 \
  "$PIPECAT_PYTHON" -m agents.pipecat.qualify \
  --receipt "$FRESH_RECEIPT" --evaluator-python "$RASA_PYTHON"
```

The fixture uses scripted responses for four domains and exercises
sender isolation, native tool replay, state commits, token usage, and
clean shutdown after an incomplete stream. With the evaluator interpreter,
the unchanged order-status scenario also runs through the stock simulator
and judge clients, which receive synthetic responses over loopback.

## Stock launcher integration

Start the agent with the pinned worker interpreter.

```sh
PYTHONPATH="$PWD:$PWD/agents/langgraph_native" "$PIPECAT_PYTHON" \
  -m agents.pipecat.server --port "$AGENT_PORT" --binding "$ADMITTED_AGENT_BINDINGS"
```

The owner provides the private binding file after release and atomic
admission. It supplies distinct capabilities for the agent Responses and
embedding routes at loopback paths ending in `/v1`, and the canonical mock
MCP route at `/mcp/`. Each entry is an object with `url` and `capability`
fields. The listener accepts up to 93 distinct sender IDs. The stock
evaluator schedules 15 concurrent conversations and each sender has a
separate Pipecat context. The evaluator process uses
`native_engine_registration("pipecat")` with the owner's admitted
simulator and judge routes.
