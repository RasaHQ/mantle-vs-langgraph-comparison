"""Exercise Deep Agents native model and tool callbacks over stock policy."""

import asyncio
import json

import httpx
from langchain_core.tools import StructuredTool
from langchain_openai import ChatOpenAI
import pytest

from agents.deepagents.reference_inputs import reference_scenarios
from agents.deepagents.session import EXCLUDED_TOOLS, StockDeepAgents, stock_deepagents_app
from langgraph_native.config import load_config
from shared_mock_data.data import CURRENT_BILL


SAMPLES = (
    ("bill_inquiry_happy_path", (
        ("How much is my mobile bill?", (
            ("transfer_to_bill_inquiry", {}), ("get_current_bill", {}),
            ("search_knowledge", {"query": "How can the bill be paid?"}),
            ("finish_task", {}, "Your June bill is $142.50, due July 15."),
            (None, {}),
        )),
    ), "get_current_bill"),
    ("order_status_happy_path", (
        ("When is my Galaxy Watch arriving?", (
            ("transfer_to_order_status", {}), ("get_orders", {}),
            ("get_order_details", {"order_id": "ORD-20260628-001"}),
            ("finish_task", {}, "It is expected July 3–5."),
            (None, {}),
        )),
    ), "get_order_details"),
    ("damaged_card_happy_path", (
        ("My River Visa is damaged.", (
            ("transfer_to_card_replace", {}), ("check_account_eligibility", {}),
            ("record_reason", {"reason": "damaged"}),
            ("choose_card", {}), ("get_customer_cards", {}), ("select_card", {"card_id": "VISA_001"}),
            ("check_card_eligibility", {"card_id": "VISA_001"}),
            (None, {}, "Is the replacement for you or an authorized user?"),
        )),
    ), "check_card_eligibility"),
    ("stolen_sim_happy_path", (
        ("My phone was stolen.", (
            ("transfer_to_sim_management", {}), ("record_incident", {"reason": "stolen"}),
            ("start_block_sim", {}),
        )),
        ("Yes", ((None, {}, "The old SIM has been blocked."),)),
    ), "block_sim"),
)


class ScriptedWire:
    def __init__(self):
        self.steps = []
        self.tool_ids = []
        self.requests = []

    def __call__(self, request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        self.requests.append(body)
        assert body["model"] == "gpt-5.2"
        assert body["reasoning_effort"] == "none"
        assert not {"max_tokens", "max_completion_tokens", "max_output_tokens"} & body.keys()
        tools = {item["function"]["name"] for item in body.get("tools", ())}
        assert not tools & EXCLUDED_TOOLS
        if tools:
            assert body["parallel_tool_calls"] is False
        name, arguments, *text = self.steps.pop(0)
        reply = {"role": "assistant", "content": text[0] if text else ""}
        if name:
            assert name in tools
            call_id = f"call-{len(self.requests)}"
            self.tool_ids.append(call_id)
            reply["tool_calls"] = [{
                "id": call_id, "type": "function",
                "function": {"name": name, "arguments": json.dumps(arguments)},
            }]
        return httpx.Response(200, json={
            "id": f"reply-{len(self.requests)}", "object": "chat.completion", "model": "gpt-5.2",
            "choices": [{"index": 0, "message": reply, "finish_reason": "tool_calls" if name else "stop"}],
        })


class Knowledge:
    def __init__(self):
        self.queries = []

    async def search(self, query, sender):
        self.queries.append((query, sender))
        return "Your payment options are listed on the bill."


async def current_bill():
    return CURRENT_BILL


def test_stock_deepagents_cohort():
    scenarios = reference_scenarios()
    assert len(scenarios) == 31
    assert {slug for slug, _, _ in SAMPLES} <= scenarios.keys()


@pytest.mark.parametrize(("slug", "turns", "asserted_tool"), SAMPLES)
def test_provider_free_stock_sample(slug, turns, asserted_tool):
    async def run():
        wire, knowledge = ScriptedWire(), Knowledge()
        seen = []
        calls = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(wire)) as http:
            model = ChatOpenAI(
                model="gpt-5.2", reasoning_effort="none", api_key="synthetic-capability",
                base_url="http://127.0.0.1/v1", http_async_client=http, max_retries=0,
            )
            session = StockDeepAgents(
                slug, model, load_config(), knowledge, [billing_tool()],
                seen.append, lambda *row: calls.append(row),
            )
            try:
                assert await session.start()
                for index, (text, steps) in enumerate(turns):
                    wire.steps.extend(steps)
                    assert await session.turn(text)
                    assert not wire.steps
                    if slug == "stolen_sim_happy_path" and index == 0:
                        assert all(event.get("tool_name") != "block_sim" for event in seen)
                matched = [event for event in seen if event["event"] == "tool_executed"
                           and event["tool_name"] == asserted_tool]
                assert len(matched) == 1
                assert not matched[0].get("is_error", False)
                assert [row[0] for row in calls] == wire.tool_ids
                assert all(row[-1] is None for row in calls)
                saved = await session.checkpointer.aget_tuple(session.settings)
                assert saved.config["configurable"]["thread_id"] == slug
                assert await session.checkpointer.aget_tuple({"configurable": {"thread_id": "other"}}) is None
                if slug == "bill_inquiry_happy_path":
                    assert knowledge.queries == [("How can the bill be paid?", slug)]
            finally:
                await session.aclose()
            assert session.closed
            assert await session.checkpointer.aget_tuple(session.settings) is None

    asyncio.run(run())


def billing_tool():
    return StructuredTool.from_function(
        coroutine=current_bill, name="get_current_bill", description="Retrieve the current bill.",
        args_schema={"type": "object", "properties": {}},
    )


def test_app_reports_native_engine_and_requires_admission():
    async def run():
        def evaluator_app(profile, session, usage, *, single_conversation):
            assert profile == "deepagents"
            assert single_conversation is True
            return session

        def deny(sender):
            raise PermissionError(sender)

        async with stock_deepagents_app(
            ("http://127.0.0.1:12345/v1", "synthetic-capability-for-offline-test"),
            config=load_config(), knowledge=Knowledge(), mcp_tools=[billing_tool()], admit=deny,
            evaluator_app=evaluator_app, usage_payload=lambda _: {},
        ) as session:
            with pytest.raises(PermissionError, match="unreleased"):
                session("unreleased", lambda _: None)

    asyncio.run(run())


def test_stock_transport_keeps_silence_and_allows_long_tool_turns():
    async def run():
        wire = ScriptedWire()
        async with httpx.AsyncClient(transport=httpx.MockTransport(wire)) as http:
            model = ChatOpenAI(
                model="gpt-5.2", reasoning_effort="none", api_key="synthetic-capability",
                base_url="http://127.0.0.1/v1", http_async_client=http, max_retries=0,
            )
            worker = StockDeepAgents(
                "sample", model, load_config(), Knowledge(), [billing_tool()],
                lambda _: None, lambda *_: None,
            )
            try:
                await worker.start()
                wire.steps = [(None, {})]
                assert await worker.turn("Can you help?") == []
                wire.steps = [("transfer_to_order_status", {}), *([("get_orders", {})] * 17),
                              (None, {}, "I found your orders.")]
                assert await worker.turn("Where is my order?") == ["I found your orders."]
                assert not wire.steps
            finally:
                await worker.aclose()

    asyncio.run(run())


def test_policy_spoken_lines_stay_out_of_the_model_history():
    """As in the LangChain lane: a paused tool's question and a resume's reply reach the
    customer, but the model sees only the greeting and its own lines (13 December loop)."""
    slug, turns, _ = next(sample for sample in SAMPLES if sample[0] == "stolen_sim_happy_path")

    async def run():
        wire, seen = ScriptedWire(), []
        async with httpx.AsyncClient(transport=httpx.MockTransport(wire)) as http:
            model = ChatOpenAI(
                model="gpt-5.2", reasoning_effort="none", api_key="synthetic-capability",
                base_url="http://127.0.0.1/v1", http_async_client=http, max_retries=0,
            )
            session = StockDeepAgents(slug, model, load_config(), Knowledge(), [billing_tool()],
                                      seen.append, lambda *_: None)
            try:
                greeting, = await session.start()
                for text, steps in turns:
                    wire.steps.extend(steps)
                    await session.turn(text)
            finally:
                await session.aclose()
        spoken = [event["text"] for event in seen if event["event"] == "bot"]
        model_lines = {step[2] for _, steps in turns for step in steps if len(step) > 2}
        policy_lines = set(spoken) - model_lines - {greeting}
        assert policy_lines, "the sample must make the policy speak a line of its own"
        for body in wire.requests:
            lines = [message["content"] for message in body["messages"]
                     if message["role"] == "assistant" and message.get("content")]
            assert lines[0] == greeting
            assert set(lines) <= model_lines | {greeting}
            assert not set(lines) & policy_lines

    asyncio.run(run())


def test_a_resumed_turn_ends_on_the_customer_message_without_an_agent_name():
    """As in the LangChain lane: notes the policy adds while resuming come before the
    customer's message, and model messages carry no agent name (13 December)."""
    slug, turns, _ = next(sample for sample in SAMPLES if sample[0] == "stolen_sim_happy_path")

    async def run():
        wire = ScriptedWire()
        async with httpx.AsyncClient(transport=httpx.MockTransport(wire)) as http:
            model = ChatOpenAI(
                model="gpt-5.2", reasoning_effort="none", api_key="synthetic-capability",
                base_url="http://127.0.0.1/v1", http_async_client=http, max_retries=0,
            )
            session = StockDeepAgents(slug, model, load_config(), Knowledge(), [billing_tool()],
                                      lambda _: None, lambda *_: None)
            try:
                await session.start()
                for text, steps in turns:
                    wire.steps.extend(steps)
                    await session.turn(text)
            finally:
                await session.aclose()
        resumed = wire.requests[-1]["messages"]
        assert resumed[-2] == {"role": "user", "content": "Yes"}
        assert resumed[-1]["role"] == "system"  # the turn's binding context, as in LangChain
        assert any(message["role"] == "system" for message in resumed[1:-2])
        assert all("name" not in message for message in resumed if message["role"] == "assistant")

    asyncio.run(run())
