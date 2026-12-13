# LiveKit Agents

The text agent uses a roomless LiveKit `AgentSession` with GPT-5.2 and reasoning effort `none`. Native tool callbacks use the stock conversation policy. Each evaluator sender has its own session and model client; no media or room service is started.

Run `./setup.sh --adapters` to install the pinned Python 3.12 dependencies. Then run `./run.sh livekit --dry-run` to exercise the native scripted fixture without provider calls. The fixture runs five scenarios and checks the worker's response and tool behavior.

`./run.sh livekit --smoke` runs one short conversation. Set `OPENAI_API_KEY` and `RASA_LICENSE` in your environment or in `.env` before running it. Use `./run.sh livekit` for the full evaluation.

The worker receives separate loopback routes for model requests, retrieval and mock tools, plus scratch and tokenizer-cache directories. The shared evaluator starts the stock simulator and judge and records the resulting conversations.

Run the offline checks with `./check.sh`.
