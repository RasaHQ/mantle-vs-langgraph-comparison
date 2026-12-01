"""Agno model and SDK tool execution for one admitted reference conversation."""

import json

from agno.models.message import Message
from agno.models.openai.responses import OpenAIResponses
from agno.tools.function import Function
from openai import AsyncOpenAI
from langchain_core.messages import AIMessage, HumanMessage

from langgraph_native.usage import Generation

from .evaluator_transport import create_app
from agents.shared_policy import ReferencePolicy


MODEL = "gpt-5.2"
MAX_STEPS = 80


def build_model(client):
    """Use the supplied agent gateway with explicit, stateless Responses settings."""
    url = client.base_url
    if (url.scheme, url.host, url.path) != ("http", "127.0.0.1", "/v1/") or not url.port:
        raise ValueError("Agno requires an owned numeric loopback model gateway")
    if client.max_retries != 0:
        raise ValueError("The shared gateway owns provider retry admission")
    return OpenAIResponses(
        id=MODEL, reasoning={"effort": "none"}, store=False, parallel_tool_calls=False,
        use_previous_response_id=False, async_client=client,
    )


class AgnoConversation:
    observes_replies = True

    def __init__(self, sender, observe, *, client, config, knowledge, mcp_tools, ledger):
        self.sender = sender
        self.model = build_model(client)
        self.ledger = ledger
        self.history = []
        self.call_ids = set()
        self.closed = False
        self.native_calls = []
        self.policy = ReferencePolicy(
            sender, config, knowledge, mcp_tools, self, observe,
            note=lambda text: self.history.append(Message(role="system", content=text)),
        )

    async def start(self):
        self.history.append(Message(role="assistant", content=self.policy.start()))
        return list(self.policy.replies)

    async def preseed(self, incoming):
        self.policy.state["events"].extend(incoming)

    def _usage(self, response, role):
        metrics = response.response_usage
        if metrics is None:
            raise ValueError("Agno model response has no provider usage")
        self.ledger.record(self.sender, Generation(
            call_type=role, model=MODEL, prompt=metrics.input_tokens,
            completion=metrics.output_tokens, cached=metrics.cache_read_tokens or 0,
        ))

    async def ainvoke(self, messages):
        """Implement the reference consent classifier's model interface."""
        native = [
            Message(role="user" if isinstance(msg, HumanMessage) else "system", content=msg.content)
            for msg in messages
        ]
        response = await self.model.aresponse(native)
        self._usage(response, "consent_classifier")
        if response.tool_executions or not response.content:
            raise ValueError("Agno did not return a consent classification")
        return AIMessage(content=response.content)

    async def _step(self):
        binding = self.policy.binding()
        messages = [Message(role="system", content=binding.prompt), *self.history,
                    Message(role="system", content=binding.context)]
        first = len(messages)
        completed = []
        failures = []
        history_notes_start = len(self.history)

        def bind(schema):
            name = schema["name"]

            async def invoke(**arguments):
                try:
                    assistant = messages[first]
                    call, = assistant.tool_calls
                    function = call["function"]
                    call_id = call["id"]
                    if (function["name"] != name or json.loads(function["arguments"]) != arguments
                            or not call_id or call_id in self.call_ids):
                        raise ValueError("Agno tool invocation differs from the native model call")
                    self.call_ids.add(call_id)
                    self.policy.say(assistant.content)
                    content = await self.policy.call_tool(name, arguments, call_id)
                    completed.append((call_id, name, arguments, content, call.get("call_id")))
                    return content
                except Exception as error:
                    failures.append(error)
                    raise

            return Function(
                name=name, description=schema["description"], parameters=schema["parameters"],
                entrypoint=invoke, skip_entrypoint_processing=True, stop_after_tool_call=True,
            )

        response = await self.model.aresponse(
            messages, tools=[bind(schema) for schema in binding.tool_schemas], tool_call_limit=1,
        )
        self._usage(response, binding.node)
        if failures:
            raise RuntimeError("Agno reference tool execution failed") from failures[0]
        assistant = messages[first]
        if not assistant.tool_calls:
            if response.tool_executions or len(messages) != first + 1:
                raise ValueError("Agno emitted an uncorrelated tool result")
            self.history.append(assistant)
            self.policy.say(assistant.content)
            return False
        execution, = response.tool_executions or []
        (call_id, name, arguments, content, wire_id), = completed
        tool_message, = messages[first + 1:]
        if (execution.tool_call_error is True
                or (execution.tool_call_id, execution.tool_name, execution.tool_args, execution.result)
                != (call_id, name, arguments, content)
                or (tool_message.tool_call_id, tool_message.content) != (call_id, content)
                or not wire_id):
            raise ValueError("Agno completion does not match the canonical tool invocation")
        self.native_calls.append({
            "item_id": call_id, "call_id": wire_id, "tool": name, "arguments": arguments,
            "result": content,
        })
        self.history[history_notes_start:history_notes_start] = messages[first:]
        await self.policy.advance()
        return True

    async def turn(self, text):
        if self.closed:
            raise ValueError("Agno session is closed")
        awaiting = self.policy.pending is not None
        resumed = await self.policy.begin(text)
        if resumed is not None:
            call_id, content = resumed
            message, = [item for item in self.history if item.role == "tool" and item.tool_call_id == call_id]
            message.content = content
            self.native_calls.append({"resumed_item_id": call_id, "result": content})
        if not awaiting:
            self.history.append(Message(role="user", content=text))
        for _ in range(MAX_STEPS):
            if self.policy.stopped or not await self._step():
                return list(self.policy.replies)
        raise RuntimeError("Agno turn exceeded the registered native dispatch bound")

    async def aclose(self):
        self.closed = True


def create_agno_app(*, client: AsyncOpenAI, config, knowledge, mcp_tools,
                    ledger, sessions, admit, max_conversations=1):
    """Bind the evaluator transport to a bounded, owner-admitted cohort."""
    from starlette.exceptions import HTTPException

    if type(max_conversations) is not int or max_conversations < 1:
        raise ValueError("Expected a positive conversation limit")
    def factory(sender, observe):
        if len(sessions) >= max_conversations:
            raise HTTPException(409, "The admitted conversation limit was reached")
        admit(sender)
        worker = AgnoConversation(
            sender, observe, client=client, config=config, knowledge=knowledge, mcp_tools=mcp_tools, ledger=ledger,
        )
        sessions.append(worker)
        return worker

    return create_app("agno", factory, ledger.payload, single_conversation=max_conversations == 1)
