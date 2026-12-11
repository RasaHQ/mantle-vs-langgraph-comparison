# Pipecat text benchmark agent

The Pipecat worker uses the shared reference policy, mock MCP tools and
knowledge index with GPT-5.2 Responses at reasoning level none. Each sender
has a separate conversation; the worker records tool calls, policy state and
usage for the evaluator.

Install the pinned environments with `./setup.sh --adapters`, then run:

```sh
./run.sh pipecat --dry-run
./run.sh pipecat --smoke
./run.sh pipecat
```

The dry run checks the Pipecat and Rasa environment locks and exercises
scripted Pipecat conversations and the evaluator over loopback without model
calls. The smoke runs one short evaluated conversation. Smoke and full runs need
an owned mode-0600 credential file containing `OPENAI_API_KEY` and
`RASA_LICENSE`; set `RASA_BENCH_CREDENTIAL_FILE` to its absolute path. They make
paid model calls. The runner starts the mock MCP service and Pipecat worker and
supplies separate loopback routes for model responses, embeddings and tools.

For additional offline checks, run:

```sh
.venv-pipecat/bin/python -m pytest agents/pipecat/test_server.py agents/pipecat/test_evaluate.py
python3 -m unittest discover -s harness -p 'test_pipecat_worker.py'
```
