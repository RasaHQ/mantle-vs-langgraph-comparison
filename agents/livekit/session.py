"""LiveKit Agents text session with transcription output and no room."""

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import tomllib
from urllib.parse import urlsplit


with Path(__file__).with_name("agent.toml").open("rb") as settings:
    AGENT_SETTINGS = tomllib.load(settings)

MODEL = AGENT_SETTINGS["model"]
REASONING_EFFORT = AGENT_SETTINGS["reasoning_effort"]
MAX_TOOL_STEPS = 80


@asynccontextmanager
async def livekit_model(address, capability):
    """Own a Responses client for the controller's per-lane agent gateway."""
    origin = urlsplit(address)
    if (origin.scheme != "http" or not origin.port
            or address != f"http://127.0.0.1:{origin.port}/v1"):
        raise ValueError("LiveKit requires the owned numeric loopback agent gateway")
    if not isinstance(capability, str) or len(capability) < 24:
        raise ValueError("LiveKit requires the per-lane gateway capability")

    import httpx
    from livekit.plugins.openai.responses import LLM
    from openai import AsyncOpenAI

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as http:
        async with AsyncOpenAI(api_key=capability, base_url=address, max_retries=0,
                               timeout=30, http_client=http) as client:
            model = LLM(model=MODEL, client=client, use_websocket=False, store=False,
                        reasoning={"effort": REASONING_EFFORT}, parallel_tool_calls=False)
            try:
                yield model
            finally:
                await asyncio.wait_for(model.aclose(), timeout=5)


class LiveKit:
    def __init__(self, policy, model, schemas, call_tool, *, on_tool=None,
                 prepare_step=None, on_reply=None):
        from livekit.agents import Agent, AgentSession, APIConnectOptions, RunContext, llm
        from livekit.agents.voice import io
        from livekit.agents.voice.agent_session import SessionConnectOptions

        class TextOutput(io.TextOutput):
            def __init__(self):
                super().__init__(label="benchmark-text", next_in_chain=None)
                self.parts = []
                self.replies = []

            async def capture_text(self, text):
                self.parts.append(text)

            def flush(self):
                reply = "".join(self.parts)
                self.parts.clear()
                if reply.strip():
                    self.replies.append(reply)
                    if on_reply is not None:
                        on_reply(reply)

        self.tool_failure = None
        self.model_failure = None
        self.prepare_step = prepare_step
        self.call_ids = set()
        self.finalizing = False

        def native_tool(schema):
            name = schema["name"]

            async def handler(context: RunContext, raw_arguments: dict[str, object]):
                if self.tool_failure is not None:
                    raise self.tool_failure
                call = context.function_call
                try:
                    if call.name != name or not call.call_id or call.call_id in self.call_ids:
                        raise ValueError("LiveKit tool call identity is missing or inconsistent")
                    self.call_ids.add(call.call_id)
                    result = await call_tool(name, raw_arguments, call.call_id)
                except Exception as exc:
                    self.tool_failure = exc
                    if on_tool is not None:
                        on_tool(call.call_id, name, raw_arguments, None, type(exc).__name__)
                    raise
                if on_tool is not None:
                    on_tool(call.call_id, name, raw_arguments, result, None)
                return result

            handler.__name__ = name
            return llm.function_tool(handler, raw_schema=schema, on_duplicate="allow")

        class TextAgent(Agent):
            async def llm_node(self, chat_ctx, tools, model_settings):
                try:
                    if prepare_step is not None:
                        step = prepare_step(chat_ctx)
                        if step is None:
                            return
                        chat_ctx, visible_schemas = step
                        tools = [native_tool(schema) for schema in visible_schemas]
                    if engine.finalizing:
                        tools = []
                        chat_ctx.add_message(
                            role="system",
                            content="Answer the latest customer message in text using the conversation and existing tool results.",
                        )
                    async for chunk in Agent.default.llm_node(self, chat_ctx, tools, model_settings):
                        yield chunk
                except Exception as exc:
                    engine.model_failure = exc
                    raise

        engine = self
        self.agent = TextAgent(instructions=policy, tools=[native_tool(schema) for schema in schemas])
        self.session = AgentSession(
            llm=model, max_tool_steps=MAX_TOOL_STEPS, user_away_timeout=None,
            turn_handling={"turn_detection": "manual", "interruption": {"enabled": False}},
            conn_options=SessionConnectOptions(llm_conn_options=APIConnectOptions(max_retry=0, timeout=30)),
        )
        self.output = TextOutput()
        self.session.input.set_audio_enabled(False)
        self.session.input.set_video_enabled(False)
        self.session.output.set_audio_enabled(False)
        self.session.output.set_video_enabled(False)
        self.session.output.transcription = self.output
        self.start_attempted = False
        self.started = False
        self.closed = False

    async def _generate(self, **settings):
        handle = self.session.generate_reply(allow_interruptions=False, **settings)
        await handle
        if self.tool_failure is not None:
            raise self.tool_failure
        if self.model_failure is not None:
            raise self.model_failure
        if error := handle.exception():
            raise error
        self.output.flush()
        return handle

    async def turn(self, text, *, may_finalize=None):
        if self.closed:
            raise ValueError("LiveKit session is closed")
        if self.tool_failure is not None:
            raise self.tool_failure
        if not self.started:
            self.start_attempted = True
            await self.session.start(self.agent, session_host=False, record=False)
            self.started = True
        self.output.parts.clear()
        self.output.replies = []
        async with asyncio.timeout(30):
            handle = await self._generate(user_input=text)
            if (not self.output.replies and may_finalize is not None and may_finalize()
                    and handle.num_steps < MAX_TOOL_STEPS):
                self.finalizing = True
                try:
                    await self._generate(tool_choice="none", tools=[])
                finally:
                    self.finalizing = False
        reply = "".join(self.output.replies)
        if not reply.strip() and self.prepare_step is None:
            raise ValueError("LiveKit returned no text")
        return reply

    async def close(self):
        if self.closed:
            return
        self.closed = True
        if self.start_attempted:
            await asyncio.wait_for(self.session.aclose(), timeout=5)
