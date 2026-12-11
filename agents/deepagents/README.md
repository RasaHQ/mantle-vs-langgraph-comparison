# Deep Agents

Deep Agents runs text conversations with GPT-5.2 and reasoning effort `none`.
It keeps a separate in-memory thread for each conversation and uses the shared
policy, tools, knowledge index, simulator and judge.

```sh
./setup.sh --adapters
./run.sh deepagents --dry-run   # scripted native checks; no keys or model calls
./run.sh deepagents --smoke     # one short conversation
./run.sh deepagents             # stock scenarios
```

The worker runs in `.venv-deepagents` using `requirements/deepagents.lock.txt`.
The worker accepts separate loopback routes for model requests, retrieval and mock
MCP tools. Live runs require
`OPENAI_API_KEY` and `RASA_LICENSE`. The dry run exercises scripted native
model and tool tests; it does not prove the full worker and evaluator lifecycle.

To run the offline tests directly after setup:

```sh
PYTHONPATH="$PWD:$PWD/agents/langgraph_native" \
  .venv-deepagents/bin/python -m pytest -q -p no:cacheprovider \
  agents/deepagents/test_session.py agents/deepagents/test_server.py
```
