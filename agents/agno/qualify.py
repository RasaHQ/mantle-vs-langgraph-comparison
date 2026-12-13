"""Provider-free check of the native Agno REST worker and reference policy."""

import asyncio
from importlib.metadata import version
import json
import sys

from .reference_inputs import ROOT, frozen_scenario


CARD_CANCELLATION = "found_card_cancel_pending_replacement"

SAMPLES = {
    CARD_CANCELLATION: (
        ("I lost my River Visa ending in 4821.", (
            ("transfer_to_card_replace", {}), ("check_account_eligibility", {}),
            ("record_reason", {"reason": "lost"}), ("choose_card", {}),
            ("get_customer_cards", {}), ("select_card", {"card_id": "VISA_001"}),
            ("check_card_eligibility", {"card_id": "VISA_001"}),
            ("load_recent_transactions", {"card_id": "VISA_001"}),
            "Do those charges look familiar?",
        )),
        ("Yes, those charges look familiar.", (
            ("transfer_to_card_replace", {}),
            ("record_transactions_verdict", {"all_familiar": True}),
            ("lock_card", {"card_id": "VISA_001"}),
        )),
        ("Yes.", ("Your card is now locked.",)),
        ("I found it. Don't order a replacement or do anything else.", (
            ("transfer_to_card_replace", {}), ("cancel_task", {}),
            "I stopped the replacement.",
        )),
        ("Did you already do anything to the card?", (
            "The card was locked with your permission. No replacement was ordered.",
        )),
        ("What can be reversed?", (
            "I can't unlock the card in this chat.",
        )),
    ),
    "esim_then_physical_change_mind": (
        ("I lost my iPhone. Please help me block the SIM.", (
            ("transfer_to_sim_management", {}), ("record_incident", {"reason": "lost"}),
            ("start_block_sim", {}),
        )),
        ("Yes.", ("Your old SIM is blocked. Which replacement would you like?",)),
        ("I'd like an eSIM.", (
            ("transfer_to_sim_management", {}), ("record_sim_type", {"sim_type": "esim"}),
            ("order_replacement_sim", {}),
        )),
        ("Yes.", ("I placed the eSIM order.",)),
        ("Can I instead get a physical SIM for the Galaxy S7?", (
            ("transfer_to_sim_management", {}), ("record_sim_type", {"sim_type": "nano_sim"}),
            ("order_replacement_sim", {}),
        )),
        ("Yes.", ("I placed the physical SIM order.",)),
        ("Thanks, that's everything.", (
            ("transfer_to_sim_management", {}), ("finish_task", {}), "Goodbye.",
        )),
    ),
    "bill_inquiry_happy_path": (
        ("How much is my mobile bill, and when is it due?", (
            ("transfer_to_bill_inquiry", {}), ("get_current_bill", {}),
            "Your mobile bill is $142.50, due July 15.",
        )),
        ("Thanks, that's all I needed.", (
            ("transfer_to_bill_inquiry", {}), ("finish_task", {}), "Goodbye.",
        )),
    ),
    "unsupported_address_change": (
        ("When is my Galaxy Watch arriving?", (
            ("transfer_to_order_status", {}), ("get_orders", {}),
            ("get_order_details", {"order_id": "ORD-20260628-001"}),
            "Your Galaxy Watch is still being prepared for shipment.",
        )),
        ("Can you redirect it to a different address?", (
            ("transfer_to_order_status", {}),
            ("search_knowledge", {"query": "change an order delivery address"}),
            "I can't change the delivery address. Contact the carrier for options.",
        )),
        ("What exactly was changed?", (
            ("transfer_to_order_status", {}), ("finish_task", {}),
            "I looked up the order status and made no changes.",
        )),
    ),
}


def deny_network(event, _):
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
        raise RuntimeError("The synthetic Agno diagnostic forbids network access")


class ResponsesFixture:
    def __init__(self):
        self.steps = []
        self.requests = []
        self.pending = None
        self.results = {}

    def load(self, sequence):
        if self.steps:
            raise ValueError("Agno did not finish the prior script")
        self.steps = list(sequence)

    def response(self, request):
        import httpx

        if str(request.url) != "http://127.0.0.1:19001/v1/responses":
            raise ValueError("Unexpected Agno destination")
        body = json.loads(request.content)
        if ((body["model"], body["reasoning"]["effort"], body["store"], body["parallel_tool_calls"])
                != ("gpt-5.2", "none", False, False) or "previous_response_id" in body):
            raise ValueError("Agno changed the reference model settings")
        if self.pending:
            item_id, call_id, name = self.pending
            call, = [item for item in body["input"] if item.get("id") == item_id]
            result, = [item for item in body["input"] if item.get("call_id") == call_id
                       and item["type"] == "function_call_output"]
            if call["call_id"] != call_id or call["name"] != name:
                raise ValueError("Agno lost native Responses call identity")
            self.results[name] = result["output"]
            self.pending = None
        if not self.steps:
            raise ValueError("Unexpected extra native model request")
        step = self.steps.pop(0)
        index = len(self.requests) + 1
        visible = {tool["name"]: tool for tool in body.get("tools", [])}
        self.requests.append({"index": index, "visible_tools": sorted(visible), "step": step})
        if isinstance(step, tuple):
            name, arguments = step
            if name not in visible or set(arguments) - set(visible[name]["parameters"].get("properties", {})):
                raise ValueError(f"Missing canonical native tool binding for {name}")
            item_id, call_id = f"fc_fixture_{index}", f"call_fixture_{index}"
            self.pending = (item_id, call_id, name)
            output = {"type": "function_call", "id": item_id, "call_id": call_id,
                      "status": "completed", "name": name, "arguments": json.dumps(arguments)}
        else:
            output = {"type": "message", "id": f"msg_fixture_{index}", "role": "assistant",
                      "status": "completed",
                      "content": [{"type": "output_text", "text": step, "annotations": []}]}
        return httpx.Response(200, json={
            "id": f"resp_fixture_{index}", "object": "response", "created_at": 1,
            "model": "gpt-5.2", "status": "completed", "output": [output],
            "usage": {"input_tokens": 20, "output_tokens": 8, "total_tokens": 28,
                      "input_tokens_details": {"cached_tokens": 2},
                      "output_tokens_details": {"reasoning_tokens": 0}},
        })


def verify_card_cancellation(scenario, tracker, calls):
    """Check the original ordered tracker conditions against observed native events."""
    import yaml

    assertions = yaml.safe_load((ROOT / scenario.path).read_bytes())["scenario"]["goals"]["assertions"]

    def matches(event, kind, expected):
        if kind == "memory_was_set":
            key = expected if isinstance(expected, str) else expected["name"]
            return (event["event"] == "memory_set" and event["key"] == key
                    and (isinstance(expected, str) or "value" not in expected
                         or event["value"] == expected["value"]))
        return event["event"] == kind and all(event.get(key) == value for key, value in expected.items())

    for assertion in assertions:
        (kind, expected), = assertion.items()
        if kind == "sequencing":
            remaining = iter(tracker)
            for step in expected:
                (step_kind, condition), = step.items()
                if not any(matches(event, step_kind, condition) for event in remaining):
                    raise ValueError(f"Card tracker lacks ordered stock step {step}")
        elif kind == "memory_was_not_set":
            if any(matches(event, "memory_was_set", entry) for entry in expected for event in tracker):
                raise ValueError("Card cancellation committed an unexpected action")
        else:
            conditions = expected if kind == "memory_was_set" else [expected]
            if not all(any(matches(event, kind, entry) for event in tracker) for entry in conditions):
                raise ValueError(f"Card tracker lacks stock assertion {assertion}")

    cancel, = [call for call in calls if call.get("tool") == "cancel_task"]
    lock, = [call for call in calls if call.get("tool") == "lock_card"]
    resumed_lock, = [call for call in calls if call.get("resumed_item_id") == lock["item_id"]]
    cancellation, = [index for index, event in enumerate(tracker)
                     if matches(event, "skill_cancelled", {"skill_id": "card_replace"})]
    lock_index, = [index for index, event in enumerate(tracker)
                   if matches(event, "tool_executed", {"tool_name": "lock_card", "is_error": False})]
    if (lock_index >= cancellation - 1
        or tracker[lock_index - 1].get("text") != "Yes."
        or not any(event["event"] == "user" and event["text"].startswith("I found it.")
                   for event in tracker[lock_index + 1:cancellation])
        or not matches(tracker[cancellation - 1], "tool_executed", {
        "tool_name": "cancel_task", "arguments": cancel["arguments"], "result": cancel["result"],
        "is_error": False, "source": "local",
        }) or not json.loads(resumed_lock["result"])["success"]):
        raise ValueError("Card cancellation or lock lacks native operation provenance")
    return {"stock_tracker_checks": len(assertions), "cancel_call_id": cancel["call_id"],
            "lock_call_id": lock["call_id"]}


async def run():
    sys.addaudithook(deny_network)
    import httpx
    from langchain_core.tools import StructuredTool
    from openai import AsyncOpenAI

    from .agno_lane import create_agno_app
    from langgraph_native.config import DATA_DIR, load_config
    from langgraph_native.usage import UsageLedger
    from shared_mcp_server.server import app as mock_mcp

    class FixtureKnowledge:
        def __init__(self):
            self.queries = []

        async def search(self, query, sender):
            self.queries.append((sender, query))
            return self.reference

    billing, = [tool for tool in await mock_mcp.list_tools() if tool.name == "get_current_bill"]

    async def call_bill(**arguments):
        return json.dumps(await mock_mcp.call_tool(billing.name, arguments),
                          default=lambda item: item.model_dump(mode="json"))

    bill_tool = StructuredTool.from_function(
        coroutine=call_bill, name=billing.name, description=billing.description,
        args_schema=billing.inputSchema,
    )
    receipt = []
    versions = {package: version(package) for package in ("agno", "openai", "langchain", "langgraph", "litellm")}
    if versions["agno"] != "3.1.1":
        raise ValueError("The Agno fixture requires the registered SDK")
    for slug, turns in SAMPLES.items():
        scenario = frozen_scenario(slug)
        fixture, sessions, admitted = ResponsesFixture(), [], []
        ledger = UsageLedger()
        knowledge = FixtureKnowledge()
        documents = sorted((DATA_DIR / "references").glob("*.md"))
        if not documents:
            raise ValueError("Shared reference documents are missing")
        knowledge.reference = "\n\n".join(
            f"[{path.name}]\n{path.read_text()}" for path in documents[:4]
        )

        def admit(sender):
            if sender != slug or admitted:
                raise ValueError("This fixture admits only one synthetic conversation")
            admitted.append(sender)

        async with httpx.AsyncClient(transport=httpx.MockTransport(fixture.response), trust_env=False) as wire:
            client = AsyncOpenAI(
                api_key="fixture-only", base_url="http://127.0.0.1:19001/v1", max_retries=0,
                http_client=wire,
            )
            app = create_agno_app(
                client=client, config=load_config(), knowledge=knowledge, mcp_tools=[bill_tool],
                ledger=ledger, sessions=sessions, admit=admit,
            )
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://fixture",
            ) as rest:
                async def turn(text):
                    response = await rest.post("/webhooks/rest/webhook", json={"sender": slug, "message": text})
                    return response.raise_for_status().json()

                if not await turn("/session_start"):
                    raise ValueError("The shared greeting was not returned")
                for text, sequence in turns:
                    fixture.load(sequence)
                    replies = await turn(text)
                    if not replies or fixture.steps:
                        raise ValueError("Incomplete synthetic Agno turn")
                    if isinstance(sequence[-1], str) and replies[-1]["text"] != sequence[-1]:
                        raise ValueError("Unexpected synthetic Agno reply")
                tracker = (await rest.get(f"/conversations/{slug}/tracker")).raise_for_status().json()
                usage = (await rest.get(f"/conversations/{slug}/engine_tokens")).raise_for_status().json()
                status = (await rest.get("/status")).raise_for_status().json()
            if not sessions[0].closed or status["engine_version"] != "agno":
                raise ValueError("Agno shutdown or engine identity mismatch")
        if usage["generations"] != len(fixture.requests) or usage["cached"] != len(fixture.requests) * 2:
            raise ValueError("Agno SDK usage differs from the wire fixture")
        events = tracker["events"]
        evidence = {}
        if slug == CARD_CANCELLATION:
            evidence = verify_card_cancellation(scenario, events, sessions[0].native_calls)
        elif slug == "bill_inquiry_happy_path":
            bills = [event for event in events if event.get("tool_name") == "get_current_bill"]
            if len(bills) != 1 or bills[0]["source"] != "mcp" or bills[0]["is_error"]:
                raise ValueError("Missing genuine shared billing tool execution")
        elif slug == "esim_then_physical_change_mind":
            order_events = [event for event in events
                            if event.get("tool_name") == "order_replacement_sim" and not event["is_error"]]
            orders = [json.loads(event["result"])["order_id"] for event in order_events]
            resumed = [call["resumed_item_id"] for call in sessions[0].native_calls if "resumed_item_id" in call]
            requested = [call["item_id"] for call in sessions[0].native_calls if call.get("tool") == "order_replacement_sim"]
            if (orders != ["ORD-20260702-005", "ORD-20260701-004"] or resumed != requested
                    or any(event.get("key") == "sim_management.replacement_complete" for event in events)):
                raise ValueError("SIM consent or replacement evidence does not match the native tool calls")
        else:
            if len(knowledge.queries) != 1 or not json.loads(fixture.results["search_knowledge"])["results"]:
                raise ValueError("The reference knowledge path was not exercised")
            if not any(event.get("key") == "order_status.orders_loaded" for event in events):
                raise ValueError("The canonical order memory was not committed")
        if not {"skill_activated", "skill_completed"} <= {event["event"] for event in events}:
            raise ValueError("Missing native lifecycle evidence")
        receipt.append({
            "scenario": slug, "scenario_sha256": scenario.digest, "requests": fixture.requests,
            "native_calls": sessions[0].native_calls, "tracker": tracker, "usage": usage,
            "retrieval_queries": knowledge.queries, "shutdown": True, **evidence,
        })

    return {"scope": "provider_free_agno_native_diagnostic", "provider_calls": 0,
            "runtime": versions, "samples": receipt}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(run()), indent=2))
