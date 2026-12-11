# CrewAI benchmark agent

CrewAI uses GPT-5.2 with reasoning set to none. The benchmark runs the CrewAI
agent and shared reference policy in separate Python environments, supplies the
same scenarios and tools as the other setups, and records the evaluator's
conversation results and worker shutdown.

From the repository root, install the environments and check the route without
provider calls:

```sh
./setup.sh --adapters
./run.sh crewai --dry-run
```

The dry run uses scripted loopback model responses and mock tools. For a live
run, export `OPENAI_API_KEY` and `RASA_LICENSE` or put them in `.env` as shown
in `.env.example`:

```sh
./run.sh crewai --smoke
./run.sh crewai
```

The smoke runs one conversation; the full run uses 31 scenarios and three runs
per scenario. Both make model calls and incur costs. Results are written under
`logs/smoke/crewai/` or `results/crewai/` respectively.

The CrewAI environment uses `requirements/crewai.lock.txt`, the lock used for
the 1 December local qualification; the complete remote measured worker
environment has not been confirmed from retained evidence. The policy environment uses
`requirements/langgraph.lock.txt`. To run the offline adapter tests, use
`./check.sh --adapters`.
