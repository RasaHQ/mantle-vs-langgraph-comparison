# Strands text agent

The Strands Agents SDK runs GPT-5.2 through the Responses stream with reasoning
effort `none` and state kept in the process. Its sequential tool executor uses
the shared reference policy, the stock mock MCP tools and the reference
knowledge index. This source (83f3a90c, the revision the targeted replacement
runs used) allows up to 80 model calls per turn. The original 1 December full
run used source 01c7e59, which allowed 24.
`./setup.sh --adapters` installs the Python 3.11 environment from
`requirements/strands.lock.txt`.

```sh
./run.sh strands --dry-run
./run.sh strands --smoke
```

The dry run starts the real Strands worker exactly as a run does, against the
shared mock MCP server and a verified tokenizer cache. It then holds one
scripted bill-inquiry conversation: a local Responses stream replays two tool
calls and a reply, and fixed embeddings stand in for retrieval. Usage is
recorded and the worker shuts down cleanly. The dry run makes no provider calls
and reads no key. It does not run the evaluator, simulator or judge. The smoke
command runs one short conversation. A smoke or full run needs `OPENAI_API_KEY`
and `RASA_LICENSE` in the environment or `.env`, and it calls paid providers.

The worker is `agents.strands.worker --stock-suite`. It takes an inherited
loopback listener and, on stdin, separate model, retrieval and mock-tool routes,
each with its own capability, plus local scratch and tokenizer directories.
One worker serves up to 93 conversations. Closing stdin shuts it down and writes
`strands-native-receipt.json` in the scratch directory. The evaluator uses the
shared Rasa environment and the stock simulator and judge.
