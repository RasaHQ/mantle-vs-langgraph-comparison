# How a CALM agent compares

This branch adds a CALM agent (Rasa Pro's flow-based setup) to the benchmark in
[`README.md`](README.md) and runs it on the same 31 scenarios, with `gpt-5.2`
and reasoning set to none.

The agent is in [`agents/calm_react_light`](agents/calm_react_light). Fixed
flows run each task step by step, and sub-agents take over the open-ended
parts. It is the agent from our earlier experiments, used as it was: unlike the
Mantle and LangGraph agents, it got no rounds of fixes for these scenarios.

## Results

The scenarios' rule-based assertions name Mantle skills, memory and tools,
which the CALM agent does not have. So here every setup is scored on the
judge's criteria alone: a conversation is resolved when the judge passes every
criterion. That is why Mantle and LangGraph score a little higher than on the
main page (29 and 26 instead of 28 and 22).

| | CALM (reasoning: none) | Mantle (reasoning: none) | LangGraph (reasoning: none) | LangGraph (reasoning: high) |
|---|---:|---:|---:|---:|
| Scenarios resolved in all 3 runs | 4/31 | **29/31** | 26/31 | 26/31 |
| Cost per reliably resolved scenario | $0.534 | **$0.099** | $0.111 | $0.248 |
| Cost per resolved conversation | $0.173 | **$0.094** | $0.102 | $0.231 |
| Cost per conversation | **$0.069** | $0.092 | $0.093 | $0.208 |
| Prompt tokens served from cache | 11.6% | **41.6%** | 12.9% | 29.1% |

The full tables and the per-scenario breakdown are in
[`results/README-judge-only.md`](results/README-judge-only.md). The CALM
transcripts are in [`results/calm/`](results/calm).

Most of CALM's failures come from two things:

- Its flows run in a fixed order. It asks which card to replace after the
  customer has already named it, and it can't lock a card, add it to a wallet,
  or look up a charge outside the step where the flow does that.
- Once a sub-agent finishes, what it looked up is gone. Asked again for a
  rewards figure or a charge it showed a minute earlier, the agent says it
  doesn't know.

## Run it

```bash
./run.sh calm --results-dir my-results
```

This runs 3 runs of all 31 scenarios, judge criteria only, and writes
`my-results/README-judge-only.md`. It takes about 25 minutes and costs about
$10 in OpenAI usage. To compare against your own runs of the other setups, use
the same `--results-dir` and run
`.venv-rasa/bin/python harness/compare.py my-results --judge-only`.

The CALM setup runs 5 conversations at a time instead of 15. CALM calls the
MCP server on every tool call, and Rasa gives up on its ping to the server after
3 seconds. At 15 conversations in parallel those pings time out and tool calls
come back empty.

If port 5005 is taken, set `RASA_PORT` to run the agent on another port.
