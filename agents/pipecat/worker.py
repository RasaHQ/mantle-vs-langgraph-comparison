"""Pipecat worker adapter for the stock text suite and an owned gateway."""

from dataclasses import dataclass
import json
from urllib.parse import urlsplit

from .pipeline import Pipecat


@dataclass(frozen=True)
class CompletedResponse:
    text: str
    calls: tuple[tuple[str, str, dict], ...]


class CheckedStream:
    """Reject broken or ambiguous streams before Pipecat dispatches tool calls."""

    def __init__(self, source, completed):
        self.source = source
        self.completed = completed

    async def __aiter__(self):
        from openai.types.responses import (
            ResponseCompletedEvent, ResponseErrorEvent, ResponseFailedEvent, ResponseIncompleteEvent,
        )

        terminal = None
        async for event in self.source:
            if terminal is not None:
                raise ValueError("Pipecat received data after the terminal event")
            if isinstance(event, ResponseCompletedEvent):
                terminal = event
            elif isinstance(event, (ResponseErrorEvent, ResponseFailedEvent, ResponseIncompleteEvent)):
                raise ValueError("Pipecat received an unsuccessful terminal event")
            else:
                yield event
        if terminal is None:
            raise ValueError("Pipecat response lacked a completed terminal event")
        response = terminal.response
        usage = response.usage
        if (response.status != "completed" or usage is None
                or any(type(n) is not int or n < 0 for n in (
                    usage.input_tokens, usage.output_tokens, usage.total_tokens,
                )) or usage.input_tokens + usage.output_tokens != usage.total_tokens):
            raise ValueError("Pipecat response lacked attributable complete usage")
        calls = tuple((item.call_id, item.name, json.loads(item.arguments))
                      for item in response.output if item.type == "function_call")
        if len(calls) > 1 or any(not call_id or not name or not isinstance(args, dict)
                                 for call_id, name, args in calls):
            raise ValueError("Pipecat received an ambiguous exclusive tool call")
        text = "".join(
            part.text for item in response.output if item.type == "message"
            for part in item.content if part.type == "output_text"
        )
        if not text.strip() and not calls:
            raise ValueError("Pipecat response lacked text or a canonical tool call")
        self.completed(CompletedResponse(text, calls))
        yield terminal

    async def close(self):
        await self.source.close()


def responses_model(client, capability, completed):
    """Bind native Responses streaming to an already owned loopback client."""
    from pipecat.services.openai.responses.llm import (
        OpenAIResponsesHttpLLMService, OpenAIResponsesReasoningConfig,
    )

    origin = urlsplit(str(client.base_url))
    if (origin.scheme != "http" or not origin.port
            or origin.netloc != f"127.0.0.1:{origin.port}"
            or origin.path.rstrip("/") != "/v1" or origin.query or origin.fragment
            or not isinstance(capability, str) or len(capability) < 24
            or client.api_key != capability or client.max_retries != 0):
        raise ValueError("Pipecat requires its owned, retry-free role gateway")

    class CheckedResponses(OpenAIResponsesHttpLLMService):
        def _create_client(self, **kwargs):
            return client

        async def _create_stream(self, params):
            return CheckedStream(await super()._create_stream(params), completed)

    return CheckedResponses(
        api_key=capability, retry_on_timeout=False,
        settings=CheckedResponses.Settings(
            model="gpt-5.2",
            reasoning=OpenAIResponsesReasoningConfig(effort="none"),
            extra={"parallel_tool_calls": False},
        ),
    )


class NativeClassifier:
    """Run the reference consent prompt on its own native Pipecat context."""

    def __init__(self, client, capability, on_usage, on_response):
        self.generation = None
        self.on_response = on_response
        model = responses_model(client, capability, self._completed)
        self.engine = Pipecat("", model, (), None, on_usage=on_usage, response_ready=self._ready)

    def _completed(self, generation):
        self.generation = generation
        self.on_response(generation)

    def _ready(self, text):
        if self.generation != CompletedResponse(text, ()):
            self.engine._fail("Consent classifier differed from its terminal response")
            return False
        return True

    async def ainvoke(self, messages):
        from langchain_core.messages import AIMessage

        self.generation = None
        self.engine.context.set_messages([
            {"role": role, "content": message.content}
            for role, message in zip(("system", "user"), messages, strict=True)
        ])
        return AIMessage(content=await self.engine.run_context())


class PipecatLane:
    """Project native completions and canonical commits into an evaluator session."""

    observes_replies = True

    def __init__(self, sender, *, client, capability, config, knowledge, mcp_tools,
                 observe, on_usage, on_response):
        from agents.shared_policy import ReferencePolicy

        self.sender = sender
        self.generation = None
        self.notes = []
        self.native_calls = []
        self.on_response = on_response
        self.classifier = NativeClassifier(client, capability, on_usage, on_response)
        self.policy = ReferencePolicy(sender, config, knowledge, mcp_tools, self.classifier,
                                      observe, note=self._note)
        binding = self.policy.binding()
        model = responses_model(client, capability, self._completed)
        self.engine = Pipecat(binding.prompt, model, binding.tool_schemas, None,
                              on_usage=on_usage, native_dispatch=self._dispatch,
                              response_ready=self._reply_ready, after_tool=self._after_tool)

    def _note(self, text):
        self.notes.append({"role": "developer", "content": text})

    def _completed(self, generation):
        self.generation = generation
        self.on_response(generation)

    def _reply_ready(self, text):
        if self.generation is None or self.generation.calls:
            return False
        if text.strip() != self.generation.text.strip():
            self.engine._fail("Pipecat text differs from its completed response")
            return False
        return True

    def _configure(self):
        context = self.engine.context
        binding = self.policy.binding()
        context.set_messages([
            {"role": "system", "content": "\n\n".join(filter(None, (binding.prompt, binding.context)))},
            *context.get_messages()[1:],
            *self.notes,
        ])
        self.notes.clear()
        self.engine.set_tools(binding.tool_schemas)

    def _replace_result(self, call_id, result):
        if not isinstance(result, str):
            return
        (message,) = [
            message for message in self.engine.context.get_messages()
            if isinstance(message, dict) and message.get("tool_call_id") == call_id
        ]
        message["content"] = result

    def _after_tool(self, call_id, result, continue_turn):
        self._replace_result(call_id, result)
        if continue_turn:
            self._configure()

    async def _dispatch(self, name, arguments, call_id):
        if self.generation is None or self.generation.calls != ((call_id, name, arguments),):
            raise ValueError("Native tool call differs from its completed response")
        self.policy.say(self.generation.text)
        result = await self.policy.call_tool(name, arguments, call_id)
        self.native_calls.append({"id": call_id, "tool": name, "arguments": arguments, "result": result})
        await self.policy.advance()
        return result, not self.policy.stopped

    async def start(self):
        greeting = self.policy.start()
        self.engine.context.add_message({"role": "assistant", "content": greeting})
        return [greeting]

    async def preseed(self, events):
        # The stock engine appends caller-provided tracker events externally.
        self.policy.state["events"].extend(events)

    async def turn(self, text):
        awaiting = self.policy.pending is not None
        resumed = await self.policy.begin(text)
        if resumed is not None:
            self._replace_result(*resumed)
            self.native_calls.append({"resumed_id": resumed[0], "result": resumed[1]})
        if not awaiting:
            self.engine.context.add_message({"role": "user", "content": text})
        if not self.policy.stopped:
            self.generation = None
            self._configure()
            reply = await self.engine.run_context()
            if reply is not None:
                self.policy.say(reply)
        return self.policy.replies

    async def aclose(self):
        try:
            await self.engine.close()
        finally:
            await self.classifier.engine.close()


def create_pipecat_app(*, client, capability, config, knowledge, mcp_tools, ledger,
                       sessions, admit, single_conversation=True):
    """Build a worker behind the owner's admitted role gateway."""
    from langgraph_native.usage import Generation
    from .evaluator_transport import create_app

    def factory(sender, observe):
        admit(sender)

        def record(usage):
            ledger.record(sender, Generation(
                call_type="pipecat_responses", model="gpt-5.2",
                prompt=usage.prompt_tokens, completion=usage.completion_tokens,
                cached=usage.cache_read_input_tokens or 0,
                cache_write=usage.cache_creation_input_tokens or 0,
            ))

        lane = PipecatLane(sender, client=client, capability=capability, config=config,
                           knowledge=knowledge, mcp_tools=mcp_tools, observe=observe,
                           on_usage=record, on_response=lambda _: None)
        sessions.append(lane)
        return lane

    def usage_payload(sender):
        usage = ledger.payload(sender)
        for lane in sessions:
            if lane.sender == sender and (lane.engine.failure or lane.classifier.engine.failure):
                return {**usage, "status": "partial", "cost_status": "partial"}
        return usage

    return create_app("pipecat", factory, usage_payload, single_conversation=single_conversation)
