"""Bind an owned LiveKit lane to the common stock conversation policy."""

from contextlib import AsyncExitStack, asynccontextmanager

from .session import LiveKit, livekit_model


class StockLiveKit:
    observes_replies = True

    def __init__(self, sender, model, config, knowledge, mcp_tools, observe, on_tool):
        from livekit.agents import llm

        from agents.shared_policy import ReferencePolicy
        from agents.shared_policy.policy import _tool_schema

        self.model = model
        self.observe = observe
        self.replies = []
        self._native_reply = False
        self.policy_history = llm.ChatContext.empty()
        self.policy = ReferencePolicy(
            sender, config, knowledge, mcp_tools, self, self._record,
            note=lambda text: self.policy_history.add_message(role="system", content=text),
        )
        executor_schemas = {}
        for _, _, tools, _, _ in self.policy.catalog.values():
            for tool in tools:
                executor_schemas[tool.name] = _tool_schema(tool)
        self.engine = LiveKit(self.policy.binding().prompt, model, executor_schemas.values(), self._call,
                              prepare_step=self._prepare_step, on_reply=self._say, on_tool=on_tool)

    def _record(self, event):
        if event["event"] == "bot":
            self.replies.append(event["text"])
            if not self._native_reply:
                self.policy_history.add_message(role="assistant", content=event["text"],
                                                created_at=event["timestamp"])
        self.observe(event)

    def _say(self, text):
        self._native_reply = True
        try:
            self.policy.say(text)
        finally:
            self._native_reply = False

    async def _call(self, name, arguments, call_id):
        result = await self.policy.call_tool(name, arguments, call_id)
        await self.policy.advance()
        return result

    async def ainvoke(self, messages):
        """Give the shared consent policy its classifier through the same LiveKit gateway."""
        from langchain_core.messages import AIMessage, HumanMessage
        from livekit.agents import APIConnectOptions, llm

        chat = llm.ChatContext.empty()
        for message in messages:
            chat.add_message(role="user" if isinstance(message, HumanMessage) else "system",
                             content=message.content)
        response = await self.model.chat(
            chat_ctx=chat, conn_options=APIConnectOptions(max_retry=0, timeout=30),
        ).collect()
        if response.tool_calls or not response.text.strip():
            raise ValueError("LiveKit consent classifier returned an invalid response")
        return AIMessage(content=response.text)

    def _prepare_step(self, chat_ctx):
        if self.policy.stopped:
            return None
        binding = self.policy.binding()
        history = chat_ctx.copy()
        history.items = [item for item in history.items if getattr(item, "role", None) != "system"]
        history.insert(self.policy_history.items)
        history.add_message(role="system", content=binding.prompt, created_at=0.0)
        if binding.context:
            history.add_message(role="system", content=binding.context)
        return history, binding.tool_schemas

    async def start(self):
        self.replies = []
        self.policy.start()
        return self.replies

    async def preseed(self, events):
        if events:
            raise ValueError("The frozen stock suite does not register initial tracker events")

    async def _resume_tool(self, call_id, result):
        history = self.engine.agent.chat_ctx.copy()
        matches = [index for index, item in enumerate(history.items)
                   if item.type == "function_call_output" and item.call_id == call_id]
        if len(matches) != 1:
            raise ValueError("LiveKit lost the pending native function result")
        index, = matches
        history.items[index] = history.items[index].model_copy(update={"output": result})
        await self.engine.agent.update_chat_ctx(history)

    async def turn(self, text):
        self.replies = []
        resumed = await self.policy.begin(text)
        if resumed is not None:
            await self._resume_tool(*resumed)
        if self.policy.stopped:
            self.policy_history.add_message(role="user", content=text)
        else:
            await self.engine.turn(text, may_finalize=lambda: not self.replies and not self.policy.stopped)
        if not self.replies:
            raise ValueError("LiveKit and the shared policy returned no text")
        return self.replies

    async def aclose(self):
        await self.engine.close()


@asynccontextmanager
async def stock_livekit_app(agent_binding, *, config, knowledge, mcp_tools, admit,
                            evaluator_app, usage_payload, on_tool=None, on_usage=None,
                            single_conversation=True):
    """Give each admitted sender its own native engine and Responses client."""
    async with AsyncExitStack() as clients:
        async def session(sender, observe):
            admit(sender)
            model = await clients.enter_async_context(livekit_model(*agent_binding))
            worker = StockLiveKit(sender, model, config, knowledge, mcp_tools, observe, on_tool)
            if on_usage is not None:
                model.on("metrics_collected", lambda row: on_usage(sender, row))
            return worker

        yield evaluator_app("livekit", session, usage_payload, single_conversation=single_conversation)
