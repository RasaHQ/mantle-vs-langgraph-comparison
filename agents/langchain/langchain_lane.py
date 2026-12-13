"""Plain LangChain's native model and tool loop over the shared stock policy."""

import asyncio
from contextvars import copy_context
from hashlib import sha256
import json
from urllib.parse import urlsplit

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_openai import ChatOpenAI
from langchain_core.tools import StructuredTool

from langgraph_native.config import load_config
from langgraph_native.text import message_text

from agents.shared_policy import ReferencePolicy

from .evaluator_transport import create_app


MAX_MODEL_STEPS_PER_TURN = 80


def lane_model(origin, capability, client):
    """Consume a Runtime-owned model gateway without a provider fallback."""
    parsed = urlsplit(origin)
    if (parsed.scheme != "http" or parsed.hostname != "127.0.0.1" or not parsed.port
            or parsed.path != "/v1" or parsed.username or parsed.password
            or parsed.query or parsed.fragment or not capability
            or client.follow_redirects or client.trust_env):
        raise ValueError("Expected the lane-owned agent gateway")
    return ChatOpenAI(
        model="gpt-5.2", reasoning_effort="none", base_url=origin, api_key=capability,
        http_async_client=client, timeout=30, max_retries=0,
    )


class FullSuiteLangChain:
    """Drive the turn-dependent policy binding using real LangChain tool IDs."""

    observes_replies = True

    def __init__(self, sender, model, knowledge, mock_tools, observe, on_usage):
        self.model = model
        self.on_usage = on_usage
        self.messages = []
        self.trace = []
        self.tool_positions = {}
        self.call_id = None
        self.closed = False

        def record(event):
            observe(event)
            self.trace.append({"origin": "reference.policy", "call_id": self.call_id, "event": event})

        def note(text):
            self.messages.append(SystemMessage(content=text))

        self.policy = ReferencePolicy(sender, load_config(), knowledge, mock_tools, self, record, note=note)

    async def start(self):
        greeting = self.policy.start()
        self.messages.append(AIMessage(content=greeting))
        return [greeting]

    async def preseed(self, events):
        if events:
            raise ValueError("The frozen stock suite has no initial tracker events")

    async def ainvoke(self, messages):
        response = await self.model.ainvoke(messages)
        self.on_usage(response, "consent")
        return response

    async def turn(self, text):
        if self.closed:
            raise ValueError("The native conversation has closed")
        self.call_id = self.policy.pending[1] if self.policy.pending else None
        try:
            continuation = await self.policy.begin(text)
        finally:
            self.call_id = None
        if continuation is not None:
            call_id, content = continuation
            index = self.tool_positions[call_id]
            self.messages[index] = self.messages[index].model_copy(update={"content": content})
            self.trace.append({"origin": "reference.continuation", "call_id": call_id, "result": content})
        self.messages.append(HumanMessage(content=text))
        for _ in range(MAX_MODEL_STEPS_PER_TURN):
            if self.policy.stopped:
                return self.policy.replies
            binding = self.policy.binding()
            tools = {spec["name"]: self._bind_tool(spec) for spec in binding.tool_schemas}
            self.trace.append({
                "origin": "langchain.model_binding", "node": binding.node,
                "prompt_sha256": sha256(binding.prompt.encode()).hexdigest(),
                "context_sha256": sha256(binding.context.encode()).hexdigest(),
                "tools_sha256": sha256(json.dumps(binding.tool_schemas, sort_keys=True).encode()).hexdigest(),
            })
            response = await self.model.bind_tools(
                list(tools.values()), parallel_tool_calls=False,
            ).ainvoke([SystemMessage(content=binding.prompt), *self.messages,
                       SystemMessage(content=binding.context)])
            self.on_usage(response, binding.node)
            self.messages.append(response)
            self.policy.say(message_text(response))
            if response.invalid_tool_calls or len(response.tool_calls) > 1:
                raise ValueError("Expected at most one validated native tool call")
            if not response.tool_calls:
                return self.policy.replies
            call, = response.tool_calls
            await self._dispatch(tools, call)
        raise RuntimeError("The native policy exceeded its per-turn model bound")

    def _bind_tool(self, spec):
        name = spec["name"]
        lane_context = copy_context()

        async def invoke(**arguments):
            # The stock policy can speak through an actual LangGraph stream.
            # Keep the lane context when the SDK adds its tool-only config.
            operation = self.policy.call_tool(name, arguments, self.call_id)
            return await asyncio.create_task(operation, context=lane_context.copy())

        return StructuredTool.from_function(coroutine=invoke, name=name, description=spec["description"],
                                            args_schema=spec["parameters"])

    async def _dispatch(self, tools, call):
        call_id = call["id"]
        if not call_id or call_id in self.tool_positions or call["name"] not in tools:
            raise ValueError("Missing, repeated, or unbound LangChain tool call")
        self.call_id = call_id
        try:
            result = await tools[call["name"]].ainvoke({**call, "type": "tool_call"})
            if not isinstance(result, ToolMessage) or result.tool_call_id != call_id:
                raise ValueError("The LangChain callback returned a different tool call")
            self.tool_positions[call_id] = len(self.messages)
            self.messages.append(result)
            self.trace.append({"origin": "langchain.tool_result", "call_id": call_id,
                               "name": call["name"], "arguments": call["args"], "result": result.content})
            await self.policy.advance()
        finally:
            self.call_id = None

    async def aclose(self):
        self.closed = True


def create_lane(model, knowledge, mock_tools, *, on_usage, engine_tokens, on_session,
                single_conversation=True):
    """Build the evaluator transport around isolated native conversation state."""
    def session(sender, observe):
        worker = FullSuiteLangChain(
            sender, model, knowledge, mock_tools, observe,
            lambda response, node: on_usage(sender, response, node),
        )
        on_session(sender, worker)
        return worker

    return create_app("langchain", session, engine_tokens, single_conversation=single_conversation)
