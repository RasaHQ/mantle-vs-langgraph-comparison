# Plain LangChain text agent

The agent uses LangChain with GPT-5.2, the shared policy and mock tools. The
recorded setup permits up to 80 model steps per turn and uses reasoning
`none`. Install the pinned environments with `./setup.sh --adapters`.
The recorded worker used Python 3.12.16; setup selects Python 3.12, so check
its patch version when reproducing the recorded environment.

```sh
./run.sh langchain --dry-run
./run.sh langchain --smoke
```

The dry run checks the local scripted gateway and binding, then runs the
LangChain policy's two scripted turn-bound tests. It makes no provider calls;
it does not exercise the worker or evaluator. The smoke command runs one
short conversation. A smoke or full run needs `OPENAI_API_KEY` and
`RASA_LICENSE` in the environment or `.env` and calls paid providers.

The worker accepts separate loopback model, retrieval and mock-tool routes,
with a capability for each route and local scratch and tokenizer directories.
Its evaluator uses the shared Rasa environment and stock simulator and judge.

For additional offline checks:

```sh
PYTHONPATH=agents/langgraph_native:. .venv-langchain/bin/python -B -m unittest agents.langchain.test_turn_bound agents.langchain.test_evaluate
```
