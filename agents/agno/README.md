# Agno benchmark agent

Agno uses GPT-5.2 with reasoning set to none, the shared reference skills,
knowledge index, mock billing tools and evaluator. It records tracker events
and token usage for each conversation. The Agno environment is reconstructed from the LangGraph lock and Agno
SDK pins; the installed freeze was not retained. It keeps the LiteLLM and Agno SDK pins, including a metadata conflict
between LiteLLM and the OpenAI SDK.

Run `./setup.sh --adapters` to prepare the environments. The live runner reads `OPENAI_API_KEY` and `RASA_LICENSE` from the
absolute credential file named by `RASA_BENCH_CREDENTIAL_FILE`.

```sh
./run.sh agno --dry-run
./run.sh agno --smoke
./run.sh agno --results-dir my-results
```

The dry run uses scripted responses and makes no provider calls. When qualified, the smoke runs one short scenario and uses the model key.
A full run writes scenario results and `run_info.json` under the selected
results directory. Live runs remain unavailable until qualification is complete. The worker
receives separate loopback model, retrieval and mock tool connections; the
evaluator communicates with it over a loopback listener.

The offline Agno diagnostic exercises billing, knowledge retrieval, SIM
replacement and card cancellation with scripted responses. It checks native
request identities, tracker events, usage and shutdown; it is not a measured
model result.
