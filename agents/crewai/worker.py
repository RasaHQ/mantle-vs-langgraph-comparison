"""CrewAI's native execution of the shared reference policy bindings."""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import json
from threading import Event
from typing import Any

from .model import Kickoff, crewai_model, drain, kickoff, native_agent
from .transport import create_app

def arguments_model(name, specification):
    """Expose the canonical tool schema through CrewAI's Pydantic input model."""
    from pydantic import BaseModel, ConfigDict, create_model

    specification = deepcopy(specification)
    # The stock MCP tools accept add-on identifiers. CrewAI's strict OpenAI
    # wire schema needs their element type spelled out for these two tools.
    if name in {"calculate_plan_cost", "apply_plan_change"}:
        for choice in specification["properties"]["addon_ids"]["anyOf"]:
            if choice.get("type") == "array" and not choice.get("items"):
                choice["items"] = {"type": "string"}

    class ToolArguments(BaseModel):
        model_config = ConfigDict(extra="forbid")

        @classmethod
        def __get_pydantic_json_schema__(cls, schema, handler):
            return deepcopy(specification)

    required = set(specification.get("required", []))
    fields = {
        name: (Any, ... if name in required else rule.get("default"))
        for name, rule in specification.get("properties", {}).items()
    }
    return create_model("ToolArguments", __base__=ToolArguments, **fields)


class CrewAIReference:
    """Let CrewAI run one bounded native decision over each shared binding."""

    observes_replies = True

    def __init__(self, model, policy_factory, sender, observe):
        self.model = model
        self.messages = []
        self.policy = policy_factory(sender, observe, self.note)
        self.call_ids = set()
        self.draining = set()

    def note(self, text):
        self.messages.append({"role": "system", "content": text})

    async def start(self):
        greeting = await self.policy.start()
        self.messages.append({"role": "assistant", "content": greeting})
        return [greeting]

    async def preseed(self, incoming):
        if incoming:
            raise ValueError("The stock conversations have no initial tracker events")

    async def aclose(self):
        try:
            await drain(self.draining)
        finally:
            await self.policy.aclose()

    def native_tool(self, schema, scope, loop):
        from crewai.tools.base_tool import Tool

        name = schema["name"]

        def execute(**validated):
            call = scope.tool_call
            if scope.stopped.is_set() or call is None or scope.tool_future is not None:
                raise ValueError("CrewAI dispatch does not match an active native tool call")
            call_id = call["id"]
            arguments = json.loads(call["function"]["arguments"])
            if (call["function"]["name"] != name or not call_id or call_id in self.call_ids
                    or any(key not in validated or validated[key] != value
                           for key, value in arguments.items())):
                raise ValueError("CrewAI dispatch changed the native tool identity or arguments")
            self.call_ids.add(call_id)
            future = asyncio.run_coroutine_threadsafe(
                self.policy.call_tool(name, arguments, call_id), loop,
            )
            scope.tool_future = future
            if scope.stopped.is_set():
                future.cancel()
            result = future.result()
            if not isinstance(result, str):
                raise TypeError("The shared reference tool did not return text")
            scope.tool_result = result
            return result

        return Tool(name=name, description=schema["description"], func=execute,
                    args_schema=arguments_model(name, schema["parameters"]), result_as_answer=True)

    def record_tool(self, result, scope):
        call = scope.tool_call
        if scope.tool_result is None:
            raise ValueError("No canonical result for CrewAI's native tool call")
        assistant, tool = result.messages[-2:]
        if (assistant.get("role") != "assistant" or assistant.get("tool_calls") != [call]
                or tool.get("role") != "tool" or tool.get("tool_call_id") != call["id"]
                or tool.get("content") != scope.tool_result):
            raise ValueError("CrewAI changed the native tool transcript")
        self.messages.extend((assistant, tool))

    def record_replies(self, start):
        self.messages.extend({"role": "assistant", "content": text}
                             for text in self.policy.replies[start:])
        return len(self.policy.replies)

    async def turn(self, text):
        self.messages.append({"role": "user", "content": text})
        resumed = await self.policy.begin(text)
        if resumed is not None:
            call_id, result = resumed
            message, = [item for item in self.messages
                        if item.get("role") == "tool" and item.get("tool_call_id") == call_id]
            if not isinstance(result, str):
                raise TypeError("The completed reference tool did not return text")
            message["content"] = result
        recorded = self.record_replies(0)
        for _ in range(80):
            if self.policy.stopped:
                return list(self.policy.replies)
            binding = await self.policy.binding()
            scope = Kickoff(Event())
            loop = asyncio.get_running_loop()
            tools = [self.native_tool(schema, scope, loop) for schema in binding.tool_schemas]
            agent = native_agent(binding.prompt, self.model, tools)
            messages = [*self.messages, {"role": "system", "content": binding.context}]
            try:
                result = await kickoff(agent, messages, scope, self.draining)
            except ValueError as error:
                if scope.empty_reply and str(error) == "Invalid response from LLM call - None or empty.":
                    return list(self.policy.replies)
                raise
            if result.tool_failures:
                raise ValueError("CrewAI reported a native tool failure")
            if scope.tool_call is None:
                if not isinstance(result.raw, str) or not result.raw.strip():
                    if scope.empty_reply:
                        return list(self.policy.replies)
                    raise ValueError("CrewAI returned no final text")
                await self.policy.say(result.raw)
                self.record_replies(recorded)
                return list(self.policy.replies)
            self.record_tool(result, scope)
            await self.policy.advance()
            recorded = self.record_replies(recorded)
        raise RuntimeError("CrewAI turn exceeded the reference policy step bound")


@asynccontextmanager
async def crewai_reference_app(policy_factory, agent_binding, observe_request, usage_payload, *, admit):
    """Bind a Runtime-owned policy and agent gateway to one evaluator conversation."""
    async with crewai_model(*agent_binding, observe_request) as model:
        def worker(sender, observe):
            admit(sender)
            return CrewAIReference(model, policy_factory, sender, observe)

        yield create_app("crewai", worker, usage_payload, single_conversation=True)
