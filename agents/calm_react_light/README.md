# calm_react_light

A CALM agent (Rasa Pro) for the same bank and telecom tasks as the Mantle and
LangGraph agents. Fixed flows run each task step by step. Sub-agents take over
the open-ended parts: reviewing transactions, reporting fraud, card advice,
order questions and choosing a replacement SIM. Tools come from the shared MCP
server in `shared_mcp_server/`.

This is the agent from our earlier experiments, used as it was. For this
benchmark we only switched the models to `gpt-5.2` (reasoning none), removed
tracing, and asked three responses to include the order ID and the device
serial number and to leave lost-device advice out of the stolen-device advice.
See [`CALM.md`](../../CALM.md) for how it scores.

## Run it

From the repo root, after `./setup.sh`:

```bash
./run.sh calm --results-dir my-results
```

This scores on the judge's criteria only, writes
`my-results/README-judge-only.md`, and takes about 25 minutes.

To chat with it, start the MCP server and the agent yourself:

```bash
.venv-rasa/bin/python -m shared_mcp_server.server          # from the repo root
cd agents/calm_react_light
MCP_SERVER_URL=http://localhost:8001/mcp/ ../../.venv-rasa/bin/rasa train
MCP_SERVER_URL=http://localhost:8001/mcp/ ../../.venv-rasa/bin/rasa inspect
```

`OPENAI_API_KEY` and `RASA_LICENSE` must be set in the environment.

## Files

- `config.yml`: CALM pipeline with `CompactLLMCommandGenerator` and a custom prompt in `custom/`
- `endpoints.yml`: MCP server, response rephraser and model groups
- `domain.yml`: slots and responses
- `data/flows/`: flows for banking and telecom
- `sub_agents/`: `transaction_reviewer`, `fraud_reporter`, `card_advisor`, `order_explorer`, `sim_replacement_advisor`
- `actions/actions.py`: one custom action that reads the SIM's blocked flag
