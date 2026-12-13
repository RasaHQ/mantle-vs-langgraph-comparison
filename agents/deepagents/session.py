"""Native Deep Agents text lane over the common stock-domain policy."""

import asyncio
from contextlib import asynccontextmanager
from functools import cache
from pathlib import Path
import tomllib
from urllib.parse import urlsplit

from langchain.agents.middleware import AgentMiddleware, ExtendedModelResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import StructuredTool

from agents.shared_policy import ReferencePolicy

PROFILE = "deepagents"
RUNTIME_PINS = {
    "deepagents": "0.7.23",
    "langchain": "1.4.3",
    "langchain-core": "1.6.7",
    "langchain-openai": "1.6.7",
    "langgraph": "1.2.12",
    "openai": "2.54.0",
}
MAX_TOOL_STEPS = 80
# The stock evaluator waits 30 s for a reply to one user turn, then resends it.
# A turn still running after this deadline is cancelled, with its provider call,
# so it can neither spend unseen nor hold the conversation for the resend.
TURN_DEADLINE_S = 25.0
with Path(__file__).with_name("agent.toml").open("rb") as handle:
    AGENT_SETTINGS = tomllib.load(handle)

EXCLUDED_TOOLS = frozenset({
    "execute", "task", "ls", "read_file", "write_file", "edit_file",
    "delete", "glob", "grep", "write_todos",
})


class TurnDeadlineExceeded(TimeoutError):
    """A turn ran past its reply deadline and was cancelled."""


@cache
def register_benchmark_profile():
    from deepagents import GeneralPurposeSubagentProfile, HarnessProfile, register_harness_profile

    register_harness_profile("openai:gpt-5.2", HarnessProfile(
        base_system_prompt="",
        excluded_tools=EXCLUDED_TOOLS,
        excluded_middleware=frozenset({"SummarizationMiddleware"}),
        general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False),
    ))


def sdk_tool(name, description, parameters):
    async def policy_dispatch_required(**_):
        raise RuntimeError("Stock tools must execute through the Deep Agents tool callback")

    return StructuredTool.from_function(
        coroutine=policy_dispatch_required, name=name, description=description,
        args_schema=parameters, return_direct=True,
    )


class PolicyMiddleware(AgentMiddleware):
    def __init__(self, session):
        self.session = session

    async def awrap_model_call(self, request, handler):
        binding = self.session.policy.binding()
        offered = {schema["name"]: sdk_tool(**schema) for schema in binding.tool_schemas}
        if ({tool.name for tool in request.tools} - EXCLUDED_TOOLS) - self.session.stock_names:
            raise ValueError("Deep Agents added an unregistered tool")
        try:
            response = await handler(request.override(
                system_message=SystemMessage(content=binding.prompt),
                messages=[*request.messages, SystemMessage(content=binding.context)],
                tools=list(offered.values()),
                model_settings={**request.model_settings, **({"parallel_tool_calls": False} if offered else {})},
            ))
        except asyncio.CancelledError:
            self.session.on_cancelled_model(binding.node)
            raise
        result = response.model_response if isinstance(response, ExtendedModelResponse) else response
        message, = (item for item in result.result if isinstance(item, AIMessage))
        if (message.invalid_tool_calls or len(message.tool_calls) > 1
                or any(call["name"] not in offered for call in message.tool_calls)):
            raise ValueError("Expected at most one of the offered stock tools")
        self.session.on_model(binding.node, message)
        if message.text.strip():
            self.session.policy.say(message.text)
        return response

    async def awrap_tool_call(self, request, handler):
        call = request.tool_call
        name, arguments, call_id = call["name"], call["args"], call.get("id")
        session = self.session
        if not call_id or call_id in session.call_ids:
            raise ValueError("Expected a unique native Deep Agents tool call identity")
        session.call_ids.add(call_id)
        try:
            result = await session.policy.call_tool(name, arguments, call_id)
        except Exception as error:
            session.on_tool(call_id, name, arguments, None, type(error).__name__)
            raise
        session.on_tool(call_id, name, arguments, result, None)
        return ToolMessage(content=result, tool_call_id=call_id, id=call_id, name=name)


class StockDeepAgents:
    observes_replies = True

    def __init__(self, sender, model, config, knowledge, mcp_tools, observe, on_tool,
                 on_model=lambda *_: None, turn_deadline_s=TURN_DEADLINE_S):
        from deepagents import create_deep_agent
        from deepagents.backends import StateBackend
        from langgraph.checkpoint.memory import InMemorySaver

        self.observe = observe
        self.model = model
        self.on_tool = on_tool
        self.on_model = on_model
        if not 0 < turn_deadline_s <= TURN_DEADLINE_S:
            raise ValueError("Expected a positive turn deadline within the evaluator's wait")
        self.turn_deadline_s = turn_deadline_s
        self.call_ids = set()
        self.pending_messages = []
        self.closed = False
        self.policy = ReferencePolicy(
            sender, config, knowledge, mcp_tools, self, self.record,
            note=lambda text: self.pending_messages.append(SystemMessage(content=text)),
        )
        catalog = {
            tool.name: tool for _, _, tools, _, _ in self.policy.catalog.values() for tool in tools
        }
        self.stock_names = frozenset(catalog)
        graph_tools = [
            sdk_tool(tool.name, tool.description, tool.tool_call_schema) for tool in catalog.values()
        ]
        register_benchmark_profile()
        self.checkpointer = InMemorySaver()
        self.settings = {"configurable": {"thread_id": sender}, "recursion_limit": 16}
        self.graph = create_deep_agent(
            model=model, tools=graph_tools, middleware=[PolicyMiddleware(self)],
            backend=StateBackend(), checkpointer=self.checkpointer,
        )

    def record(self, event):
        # As in the LangChain lane, the model's history holds the greeting, the
        # customer's turns and the model's own messages and tool results. Lines the
        # shared policy speaks itself (a paused tool's question, a resumed tool's
        # acknowledgement) reach the evaluator but are not added to that history:
        # added, a resumed turn ended on an assistant line and the model repeated
        # no-op record_* tools until the turn timed out (traced 13 December).
        self.observe(event)

    def on_cancelled_model(self, node):
        """Record a provider call cancelled in flight: its usage is unknown, not zero."""
        self.on_model(node, AIMessage(content=""))

    async def ainvoke(self, messages):
        """Run the stock consent classifier through the lane's agent gateway."""
        try:
            reply = await self.model.ainvoke(messages)
        except asyncio.CancelledError:
            self.on_cancelled_model("consent_classifier")
            raise
        self.on_model("consent_classifier", reply)
        return reply

    async def start(self):
        greeting = self.policy.start()
        self.pending_messages.append(AIMessage(content=greeting))
        return [greeting]

    async def preseed(self, events):
        if events:
            raise ValueError("Stock Deep Agents does not admit external tracker writes")

    async def turn(self, text):
        if self.closed:
            raise ValueError("Deep Agents session is closed")
        try:
            async with asyncio.timeout(self.turn_deadline_s) as deadline:
                return await self._turn(text)
        except TimeoutError as error:
            if not deadline.expired():
                raise
            raise TurnDeadlineExceeded(
                f"Deep Agents turn passed its {self.turn_deadline_s:g} s reply deadline and was "
                f"cancelled after {len(self.call_ids)} tool calls in this conversation"
            ) from error

    async def _turn(self, text):
        # Same order as the LangChain lane: notes the policy adds while resuming, then
        # the resumed tool result (replacing its placeholder in place), then the
        # customer's message last, so the model answers the customer.
        resumed = await self.policy.begin(text)
        if resumed is not None:
            call_id, result = resumed
            self.pending_messages.append(ToolMessage(content=result, tool_call_id=call_id, id=call_id))
        self.pending_messages.append(HumanMessage(content=text))
        for _ in range(MAX_TOOL_STEPS):
            if self.policy.stopped:
                break
            messages, self.pending_messages = self.pending_messages, []
            state = await self.graph.ainvoke({"messages": messages}, self.settings)
            if not isinstance(state["messages"][-1], ToolMessage):
                break
            await self.policy.advance()
        else:
            raise RuntimeError("Deep Agents exhausted the per-turn tool step limit")
        # Preserve silence on the wire so the evaluator can assess it without
        # turning a valid empty response into a transport failure.
        return self.policy.replies

    async def aclose(self):
        await self.checkpointer.adelete_thread(self.settings["configurable"]["thread_id"])
        self.pending_messages.clear()
        self.closed = True


@asynccontextmanager
async def stock_deepagents_app(agent_binding, *, config, knowledge, mcp_tools, admit,
                               evaluator_app, usage_payload, on_tool=lambda *_: None, on_model=lambda *_: None,
                               single_conversation=True):
    """Build the evaluator app using the owner's gateway and stock dependencies."""
    from importlib.metadata import version

    import httpx
    from langchain_openai import ChatOpenAI

    address, capability = agent_binding
    route = urlsplit(address)
    if not route.port or address != f"http://127.0.0.1:{route.port}/v1":
        raise ValueError("Deep Agents requires the owned numeric loopback gateway")
    if not isinstance(capability, str) or len(capability) < 24:
        raise ValueError("Deep Agents requires a per-lane gateway capability")
    if any(version(package) != pin for package, pin in RUNTIME_PINS.items()) or config.model != AGENT_SETTINGS["model"]:
        raise ValueError("Unexpected Deep Agents runtime or stock model")

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=30) as client:
        model = ChatOpenAI(
            model=config.model, reasoning_effort=AGENT_SETTINGS["reasoning_effort"], timeout=30, max_retries=0,
            base_url=address, api_key=capability, http_async_client=client,
        )

        sessions = []

        def session(sender, observe):
            admit(sender)
            worker = StockDeepAgents(
                sender, model, config, knowledge, mcp_tools, observe,
                lambda *row: on_tool(sender, *row), lambda *row: on_model(sender, *row),
            )
            sessions.append(worker)
            return worker

        yield evaluator_app(PROFILE, session, usage_payload, single_conversation=single_conversation)
        if any(not worker.closed for worker in sessions):
            raise RuntimeError("Deep Agents checkpoint cleanup failed")
