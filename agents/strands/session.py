"""Native Strands agent loop over the common stock scenario policy."""

from langchain_core.messages import AIMessage
from strands import Agent
from strands._middleware.stages import InvokeModelStage
from strands.hooks import AfterModelCallEvent, AfterToolCallEvent, BeforeModelCallEvent
from strands.models.openai_responses import OpenAIResponsesModel
from strands.tools.executors import SequentialToolExecutor
from strands.types._events import ToolResultEvent
from strands.types.tools import AgentTool

from langgraph_native.usage import Generation

from agents.shared_policy import ReferencePolicy
from agents.shared_policy.policy import _tool_schema

_BOUNDARY = "[Strands policy boundary]"
MODEL_CALL_LIMIT = 80


def _native_schema(schema):
    return {"name": schema["name"], "description": schema["description"],
            "inputSchema": {"json": schema["parameters"]}}


class NativeTool(AgentTool):
    def __init__(self, schema, session):
        super().__init__()
        self.schema = schema
        self.session = session

    @property
    def tool_name(self):
        return self.schema["name"]

    @property
    def tool_type(self):
        return "function"

    @property
    def tool_spec(self):
        return _native_schema(self.schema)

    async def stream(self, tool_use, invocation_state, **kwargs):
        call_id = tool_use["toolUseId"]
        output = await self.session.dispatch(self.tool_name, tool_use["input"], call_id)
        yield ToolResultEvent({"toolUseId": call_id, "status": "success", "content": [{"text": output}]})


class MeteredResponsesModel(OpenAIResponsesModel):
    """Preserve explicit zero cached tokens, which the pinned SDK drops."""

    def _format_chunk(self, event):
        chunk = super()._format_chunk(event)
        if "metadata" in chunk:
            details = getattr(event["data"], "input_tokens_details", None)
            cached = getattr(details, "cached_tokens", None)
            if type(cached) is not int:
                raise ValueError("OpenAI response omitted cached token usage")
            chunk["metadata"]["usage"]["cacheReadInputTokens"] = cached
        return chunk


class StrandsSuite:
    observes_replies = True

    def __init__(self, sender, model, config, knowledge, mcp_tools, ledger, observe):
        self.sender, self.model, self.config = sender, model, config
        self.ledger = ledger
        self.native_calls = {}
        self.failure = None
        self.closed = False
        self.policy = ReferencePolicy(sender, config, knowledge, mcp_tools, self, observe, note=self._note)
        names = {tool.name: tool for _, _, tools, _, _ in self.policy.catalog.values() for tool in tools}
        self.agent = self._agent([NativeTool(_tool_schema(tool), self) for tool in names.values()])
        self.agent.add_hook(self._before_model, BeforeModelCallEvent)
        self.agent.add_hook(self._after_model, AfterModelCallEvent)
        self.agent.add_hook(self._after_tool, AfterToolCallEvent)
        self.agent._middleware_registry.add_middleware(InvokeModelStage, self._model_context)

    def _agent(self, tools, **kwargs):
        return Agent(model=self.model, tools=tools, callback_handler=None, context_manager=False,
                     tool_executor=SequentialToolExecutor(), retry_strategy=None, **kwargs)

    def _note(self, text):
        # The Responses adapter serializes developer messages as trusted input.
        self.agent.messages.append({"role": "developer", "content": [{"text": text}]})

    async def start(self):
        greeting = self.policy.start()
        self.agent.messages.append({"role": "assistant", "content": [{"text": greeting}]})
        return [greeting]

    async def preseed(self, incoming):
        # The reference preseed appends tracker events without writing domain memory.
        self.policy.state["events"].extend(incoming)

    async def _model_context(self, context, next_handler):
        binding = self.policy.binding()
        context.system_prompt = binding.prompt
        context.messages.append({"role": "developer", "content": [{"text": binding.context}]})
        context.tool_specs = [_native_schema(schema) for schema in binding.tool_schemas]
        async for event in next_handler(context):
            yield event

    def _before_model(self, event):
        if self.failure or self.policy.stopped:
            event.cancel = _BOUNDARY
        elif event.invocation_state.setdefault("cycles", 0) >= MODEL_CALL_LIMIT:
            raise RuntimeError("Strands reached the model-call bound")
        else:
            event.invocation_state["cycles"] += 1

    def _usage(self, message, call_type):
        usage = message.get("metadata", {}).get("usage") or {}
        if not {"inputTokens", "outputTokens", "totalTokens"} <= usage.keys():
            raise ValueError("Strands response omitted token usage")
        prompt, completion, total = (usage[k] for k in ("inputTokens", "outputTokens", "totalTokens"))
        cached = usage.get("cacheReadInputTokens")
        if (any(type(n) is not int or n < 0 for n in (prompt, completion, total, cached))
                or cached > prompt or prompt + completion != total or total == 0):
            raise ValueError("Invalid Strands response token usage")
        self.ledger.record(self.sender, Generation(call_type=call_type, model=self.config.model,
                                                   prompt=prompt, completion=completion, cached=cached))

    def _after_model(self, event):
        if not event.stop_response or self.failure or self.policy.stopped:
            return
        message = event.stop_response.message
        blocks = message["content"]
        tool_calls = [block["toolUse"] for block in blocks if "toolUse" in block]
        if (len(tool_calls) > 1 or event.stop_response.stop_reason not in {"tool_use", "end_turn", "stop_sequence"}
                or bool(tool_calls) != (event.stop_response.stop_reason == "tool_use")):
            raise ValueError("Unexpected Strands model response")
        self._usage(message, self.policy.node)
        text = "".join(block.get("text", "") for block in blocks)
        if text.strip():
            self.policy.say(text)

    def _after_tool(self, event):
        if event.exception is not None:
            self.failure = event.exception
            return
        call_id = event.tool_use["toolUseId"]
        row = self.native_calls.get(call_id)
        if (row is None or event.result["toolUseId"] != call_id
                or event.result["content"] != [{"text": row["native_output"]}]):
            self.failure = ValueError("The native tool callback differs from canonical dispatch")
        else:
            row["native_callback"] = True

    async def ainvoke(self, messages):
        """Run the stock ambiguous-consent prompt through a tool-free Strands invocation."""
        classifier = self._agent([], system_prompt=messages[0].content)
        try:
            def account(event):
                if event.stop_response:
                    self._usage(event.stop_response.message, "consent")

            classifier.add_hook(account, AfterModelCallEvent)
            result = await classifier.invoke_async(messages[-1].content)
            if result.stop_reason not in {"end_turn", "stop_sequence"}:
                raise ValueError("Strands consent classifier did not finish")
            return AIMessage(content="".join(block.get("text", "") for block in result.message["content"]))
        finally:
            classifier.cleanup()

    async def dispatch(self, name, arguments, call_id):
        if not call_id or call_id in self.native_calls:
            raise ValueError("Invalid or repeated Strands tool call")
        output = await self.policy.call_tool(name, arguments, call_id)
        if not isinstance(output, str):
            raise ValueError("Expected string output from the common policy tool")
        self.native_calls[call_id] = {"id": call_id, "tool": name, "arguments": arguments,
                                      "native_output": output, "native_callback": False}
        await self.policy.advance()
        return output

    def _resume_tool(self, call_id, output):
        row = self.native_calls[call_id]
        if not row["native_callback"] or "resolved_output" in row or not isinstance(output, str):
            raise ValueError("The consent result does not match a pending native call")
        result, = [block["toolResult"] for msg in self.agent.messages for block in msg["content"]
                   if block.get("toolResult", {}).get("toolUseId") == call_id]
        result["content"] = [{"text": output}]
        row["resolved_output"] = output

    async def turn(self, text):
        resumed = await self.policy.begin(text)
        if resumed is not None:
            self._resume_tool(*resumed)
        result = await self.agent.invoke_async(text)
        if self.failure:
            raise RuntimeError("Strands native tool execution failed") from self.failure
        if self.policy.stopped:
            boundary = self.agent.messages.pop()
            if boundary["content"] != [{"text": _BOUNDARY}]:
                raise ValueError("Strands did not stop at the policy boundary")
        elif result.stop_reason not in {"end_turn", "stop_sequence"}:
            raise ValueError("Strands did not finish the turn")
        return self.policy.replies

    async def aclose(self):
        self.agent.cleanup()
        self.closed = True
