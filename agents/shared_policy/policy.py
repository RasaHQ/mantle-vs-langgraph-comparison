"""Run the reference policy operations with a native SDK owning model/tool calls."""

from dataclasses import dataclass
from datetime import datetime
from functools import partial
import json

from langchain.tools import ToolRuntime
from langchain_core.messages import SystemMessage, ToolMessage
from langgraph.graph import END

from langgraph_native import events, prompts
from langgraph_native.flows import block_sim
from langgraph_native.graph import _enter
from langgraph_native.middleware import _router_first_hints, _summary, _transfers_to_finished
from langgraph_native.responses import Utterance, default_responses
from langgraph_native.skill_catalog import skills_catalog_section
from langgraph_native.specialists import load_accounts
from langgraph_native.state import ACCOUNT_ADVISORY, SIM_MANAGEMENT
from langgraph_native.tooling import CONTINUE, SUPERVISOR, mcp_event

from .catalog import specialist_policies
from .operations import block_ask, offer_resume


def turn_context(config, skill_id, state):
    channel = state.get("channel") or "rest"
    parts = [
        config.channel_rules(channel),
        f"Current date and time: {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        _summary(skill_id, state, config),
    ]
    if config.skill_catalog_each_turn:
        parts.append(skills_catalog_section())
    if config.router_first and skill_id is None:
        parts.append(_router_first_hints(state))
    return "\n\n".join(part for part in parts if part)


class AwaitingCustomer(Exception):
    """A reference operation has asked for an answer before it can commit."""


@dataclass(frozen=True)
class PolicyBinding:
    node: str
    skill: str | None
    prompt: str
    context: str
    tool_schemas: tuple[dict, ...]


def _tool_schema(tool):
    schema = tool.tool_call_schema
    parameters = schema if isinstance(schema, dict) else schema.model_json_schema()
    return {"name": tool.name, "description": tool.description, "parameters": parameters}


class ReferencePolicy:
    """Conversation-local state over the complete stock specialist catalog."""

    def __init__(self, sender, config, knowledge, mcp_tools, classifier, observe, *, note):
        self.config = config
        self.catalog = specialist_policies(mcp_tools)
        if "get_current_bill" not in self.catalog["bill_inquiry"][4]:
            raise ValueError("The shared billing MCP server must be available")
        self.observe, self.note = observe, note
        self.state = {"channel": "rest", "memory": {}, "events": []}
        self.runtime = {"configurable": {
            "thread_id": sender, "knowledge": knowledge, "chat_model": classifier,
            "ask_customer": self._ask,
        }}
        self.node = SUPERVISOR
        self.pending = None
        self.entering = False
        self.answer = None
        self.replies = []

    def _record(self, event):
        self.state["events"].append(event)
        if event["event"] == "bot":
            self.replies.append(event["text"])
        self.observe(event)

    def say(self, text):
        if text:
            self._record(events.bot(text))

    def start(self):
        greeting = default_responses().render(Utterance(name="utter_greet"))
        self.say(greeting)
        return greeting

    def _ask(self, question):
        if self.answer is None:
            raise AwaitingCustomer(question)
        return self.answer

    def _apply(self, update):
        self.state["memory"].update(update.get("memory", {}))
        for key in ("started", "paused", "active", "block_unanswered"):
            if key in update:
                self.state[key] = update[key]
        prior = {id(event) for event in self.state["events"]}
        for event in update.get("events", []):
            if id(event) in prior:
                continue
            if self.answer is not None and (
                (event["event"] == "bot" and event["text"] == self.pending_question)
                or event["event"] == "user"
            ):
                continue
            self._record(event)
        for message in update.get("messages", []):
            if isinstance(message, SystemMessage):
                self.note(message.content)

    def _pause(self, operation, question, call_id=None):
        self.pending = (operation, call_id)
        self.pending_question = question
        self.say(question)

    async def begin(self, text):
        self.replies = []
        self.state["events"].append(events.user(text, "rest"))
        if self.pending is None:
            self.node = SUPERVISOR if self.config.router_first else self.state.get("active") or SUPERVISOR
            return None
        operation, call_id = self.pending
        self.pending = None
        self.answer = text
        try:
            result = await operation()
        finally:
            self.answer = None
        if not self.pending:
            await self._advance()
        return (call_id, result) if call_id else None

    def _available(self):
        _, _, tools, gates, _ = self.catalog[self.node]
        finished = _transfers_to_finished(self.state)
        return {
            tool.name: tool for tool in tools if tool.name not in finished
            and (tool.name not in gates or gates[tool.name](self.state["memory"]))
        }

    def binding(self):
        skill, body, _, _, _ = self.catalog[self.node]
        return PolicyBinding(
            self.node, skill, prompts.static_prompt(self.config, body),
            turn_context(self.config, skill, self.state),
            tuple(_tool_schema(tool) for tool in self._available().values()),
        )

    async def call_tool(self, name, arguments, call_id):
        if self.stopped:
            raise ValueError("Reference policy is waiting for customer input")
        tool = self._available().get(name)
        if tool is None:
            raise ValueError("Native SDK called a tool outside its visible reference binding")
        operation = partial(self._execute, tool, arguments, call_id)
        try:
            return await operation()
        except AwaitingCustomer as prompt:
            self._pause(operation, str(prompt), call_id)
            return '{"status":"awaiting_customer"}'

    async def _execute(self, tool, arguments, call_id):
        if tool.name in self.catalog[self.node][4]:
            result = await tool.ainvoke({
                "type": "tool_call", "id": call_id, "name": tool.name, "args": arguments,
            })
            content = result.content if isinstance(result, ToolMessage) else str(result)
            if not isinstance(content, str):
                content = json.dumps(content, ensure_ascii=False, allow_nan=False)
            self._record(mcp_event(
                tool.name, arguments, content,
                is_error=getattr(result, "status", None) == "error"
                or (isinstance(content, str) and content.lower().startswith("error")),
            ))
            return content

        runtime = ToolRuntime(
            state=self.state, context=None, config=self.runtime, stream_writer=lambda _: None,
            tool_call_id=call_id, store=None,
        )
        if tool.coroutine is None:
            raise ValueError("Expected an asynchronous reference tool")
        result = await tool.coroutine(runtime=runtime, **arguments)
        update = result.update
        messages = [msg for msg in update["messages"] if isinstance(msg, ToolMessage)
                    and msg.tool_call_id == call_id]
        message, = messages
        self._apply(update)
        if result.goto:
            self.node = result.goto
            self.entering = True
        return message.content

    async def advance(self):
        if self.pending is None:
            await self._advance()

    async def _advance(self):
        if not self.entering:
            return
        while self.node == CONTINUE:
            try:
                await self._resume()
            except AwaitingCustomer as prompt:
                self._pause(self._resume, str(prompt))
                return
        self.entering = False
        if self.node == block_sim.CHECK:
            try:
                await self._start_block()
            except AwaitingCustomer as prompt:
                self._pause(self._answer_block, str(prompt))
        elif self.node in self.catalog and self.node != SUPERVISOR:
            update = (await load_accounts(self.state) if self.node == ACCOUNT_ADVISORY
                      else _enter(self.node)(self.state))
            self._apply(update)

    async def _resume(self):
        command = await offer_resume(self.state, self.runtime)
        self._apply(command.update)
        self.node = command.goto

    async def _start_block(self):
        self._apply(await block_sim.block_check(self.state))
        if block_sim._after_check(self.state) == block_sim.DEVICE:
            self._apply(await block_sim.block_device(self.state))
            self.node = SIM_MANAGEMENT
        else:
            await self._answer_block()

    async def _answer_block(self):
        self._apply(await block_ask(self.state, self.runtime))
        next_step = block_sim._after_ask(self.state)
        if next_step == block_sim.APPLY:
            self._apply(await block_sim.block_apply(self.state))
            self._apply(await block_sim.block_device(self.state))
        elif next_step == block_sim.DECLINE:
            self._apply(await block_sim.block_decline(self.state))
        else:
            self._apply(await block_sim.block_defer(self.state))
        self.node = SIM_MANAGEMENT

    @property
    def stopped(self):
        return self.pending is not None or self.node == END
