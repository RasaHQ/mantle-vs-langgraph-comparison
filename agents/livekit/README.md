# LiveKit Agents

The text agent uses a roomless LiveKit `AgentSession` with GPT-5.2 and reasoning effort `none`. Native tool callbacks use the active stock conversation policy. The session accepts Responses traffic through its assigned numeric loopback gateway. Each evaluator sender has its own LiveKit session and model client.

The benchmark controller supplies the stock configuration, REST evaluator transport, release and budget admission callback, and metered engine usage. It runs the stock simulator and judge and supplies the stock knowledge index and mock tools to the shared reference policy. The LiveKit worker records native replies and tool calls in the shared tracker without starting media or room services.

Install from a resolved lock for `requirements/livekit.in` in a dedicated Python 3.12 environment. The controller can import `stock_livekit_app` from `agents.livekit.worker` and use the existing harness to stage and score stock scenarios.

The native process entry is `python -B -m agents.livekit.server --listener-fd FD`.
Pass an inherited listening IPv4 loopback socket and one newline-terminated
binding on standard input. The binding supplies the owned agent and retrieval
gateway ports and capabilities, the mock MCP port and token, a tokenizer
cache, and a scratch directory. The process closes on standard input EOF.
The stock evaluator controls concurrency across independently owned senders. The evaluator registers the `livekit` engine in its own process.
