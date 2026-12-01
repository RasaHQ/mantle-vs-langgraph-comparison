# Agno benchmark agent

The Agno worker uses GPT-5.2 with reasoning set to none. It runs one
conversation per worker with the same reference skill prompts, tool
schemas, knowledge index, mock billing service and evaluator endpoints.
Native Responses calls retain their item and call IDs across turns.
The worker exposes tracker events and cache-aware engine usage.

`create_agno_app` in `agno_lane.py` accepts the shared knowledge index,
billing tool bindings, metered loopback agent client, and a conversation
admission callback. `evaluate_agno_attempt` in `evaluate.py` validates the
31 frozen scenarios and evaluator configuration, then runs one admitted
attempt with the shared simulator and judge. The caller supplies release
verification, an atomic reservation and Agno assertion registration.

Use the Agno SDK pins in `requirements/agno-sdk.txt` with a compatible
worker environment containing the reference policy and server dependencies.
The evaluator uses its separate pinned environment.

```sh
PYTHONPATH="$PWD/agents/langgraph_native:$PWD" \
LITELLM_LOCAL_MODEL_COST_MAP=True \
python -B -m agents.agno.qualify
```

This diagnostic exercises billing, order knowledge retrieval, SIM
replacement, and cancellation after a consented card lock. It uses only
scripted Responses and deterministic reference excerpts. A result collection belongs
under `results/agno/<timestamp>/` with the original per-scenario artifact
format and run metadata.

The supervised service starts with
`python -B -m agents.agno.worker --listener-fd FD`. Supply role bindings,
the shared mock MCP port, an admitted conversation count, and owned scratch
and tokenizer directories as a JSON line on stdin. The process uses the
inherited loopback listener and accepts distinct stock evaluator senders
up to the admitted count. The stock evaluator controls its concurrency.
Close stdin to stop the worker and collect its usage receipt.
