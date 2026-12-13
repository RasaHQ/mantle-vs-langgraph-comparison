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

## Turn deadline

The stock evaluator waits 30 s for the reply to one user turn and then sends it
again. As in every adapter (the evaluator transport's `TURN_DEADLINE_S`), a turn
that is still running after 25 s is cancelled: the worker stops waiting for its
provider call and starts no further one, and the conversation fails with
`TurnDeadlineExceeded` in `worker.log`; the evaluator's resends then fail at once
(HTTP 500) and do not queue behind the cancelled turn. A provider call already sent
can still finish at OpenAI and be billed; cancelling does not undo it. That is why,
in this lane, a provider call cancelled in flight counts as
missing usage, so that conversation's cost reads as partial, never as complete.
The worker's shutdown record (`run_info.json`, `worker_shutdown`) carries the
usage of every conversation, including failed ones, which the evaluator does not
fetch itself.

## What the model sees

The lane sends the model the same requests as the LangChain lane: byte for byte on
the four scripted samples in `test_session.py`. The history holds the greeting, the
customer's turns and the model's own messages and tool results. Lines the shared
policy speaks itself, such as the question of a tool that waits for the customer, go
to the customer but not into that history. At the start of a turn, notes the policy
adds while resuming come first and the customer's message last. Model messages carry
no agent name.

Until 13 December this lane also added those policy lines to the history, put the
customer's message before the policy's notes, and named its model messages; the
LangChain lane did none of these. After a resumed card-replacement turn the history then
ended on an assistant line, and the model repeated no-op `record_reason` and
`record_transactions_verdict` calls until the turn timed out. The turn was not
cancelled: it kept calling the model, the resends queued behind it, and its spend
was not recorded. Both 1 December Deep Agents timeouts were of that kind. The
1 December row was measured on that earlier code; see the main README.
