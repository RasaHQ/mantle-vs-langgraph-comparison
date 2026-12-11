# Agno benchmark agent

Agno uses GPT-5.2 with reasoning set to none, the shared reference skills,
knowledge index, mock billing tools and evaluator. It records tracker events
and token usage for each conversation. The Agno environment is reconstructed from the LangGraph lock and Agno
SDK pins; the installed freeze was not retained. It keeps the original layered
versions, including a metadata conflict between LiteLLM and the OpenAI SDK.

Run `./setup.sh --adapters` to prepare the environments. Set `OPENAI_API_KEY`
for the model and `RASA_LICENSE` for the evaluator in `.env` or the shell.

```sh
./run.sh agno --dry-run
./run.sh agno --smoke
./run.sh agno --results-dir my-results
```

The dry run uses scripted responses and makes no provider calls. The smoke
runs one short scenario and uses the model key. A full run writes scenario
results and `run_info.json` under the selected results directory. The worker
receives separate loopback model, retrieval and mock tool connections; the
evaluator communicates with it over a loopback listener.

The offline Agno diagnostic exercises billing, knowledge retrieval, SIM
replacement and card cancellation with scripted responses. It checks native
request identities, tracker events, usage and shutdown; it is not a measured
model result.
