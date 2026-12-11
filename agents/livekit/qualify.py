"""Exercise the common stock policy over LiveKit's native Responses stream."""

import asyncio
from hashlib import sha256
import json

from .fixture_stream import MESSAGE, TOOL_CALL, loopback_responses
from .session import MODEL, REASONING_EFFORT, livekit_model
from .worker import StockLiveKit


SAMPLES = {
    "bill_inquiry_happy_path": (
        ("How much is my mobile bill?", (
            ("transfer_to_bill_inquiry", {}), ("get_current_bill", {}),
            "Your June mobile bill is $142.50, due July 15.",
        )),
    ),
    "order_status_happy_path": (
        ("When is my Galaxy Watch arriving?", (
            ("transfer_to_order_status", {}), ("get_orders", {}),
            ("get_order_details", {"order_id": "ORD-20260628-001"}),
            "Your Galaxy Watch is being prepared for shipment.",
        )),
    ),
    "wrong_order_item_focus": (
        ("Which cost more, the Galaxy Watch or the router?", (
            ("transfer_to_order_status", {}), ("get_orders", {}),
            ("get_order_details", {"order_id": "ORD-20260628-001"}),
            ("get_order_details", {"order_id": "ORD-20260615-002"}),
            "", "The Galaxy Watch cost CHF 299. The router was included at no extra charge.",
        )),
    ),
    "damaged_card_happy_path": (
        ("My debit card is damaged. Can you replace it?", (
            ("transfer_to_card_replace", {}), ("check_account_eligibility", {}),
            ("record_reason", {"reason": "damaged"}), ("choose_card", {}),
            ("get_customer_cards", {}), "Which card is damaged?",
        )),
    ),
    "esim_then_physical_change_mind": (
        ("I lost my phone and want to block my SIM.", (
            ("transfer_to_sim_management", {}), ("record_incident", {"reason": "lost"}),
            ("start_block_sim", {}),
        )),
        ("Please go ahead and block it.", ("yes", "Your old SIM is blocked.")),
    ),
}


def output_item(index, step):
    if isinstance(step, str):
        return {**MESSAGE, "id": f"msg_stock_{index}",
                "content": [{**MESSAGE["content"][0], "text": step}]}
    name, args = step
    return {**TOOL_CALL, "id": f"fc_stock_{index}", "call_id": f"call_stock_{index}",
            "name": name, "arguments": json.dumps(args)}


class FixtureKnowledge:
    async def search(self, query, conversation_id):
        raise ValueError("This sample has no scripted retrieval query")


async def exercise(slug, turns):
    from langchain_core.tools import StructuredTool
    from langgraph_native.config import load_config

    from shared_mcp_server.server import get_current_bill

    async def bill():
        return get_current_bill()

    mcp_tool = StructuredTool.from_function(name="get_current_bill", coroutine=bill,
                                           description="Get the current mobile bill.")
    outputs = [output_item(index, step) for index, step in enumerate(
        (step for _, steps in turns for step in steps), 1,
    )]
    capability = "fixture-only-gateway-capability"
    callbacks = []
    transcript = []
    tracker = []
    sender = f"livekit.{slug}"
    with loopback_responses(outputs, capability=capability) as (address, requests):
        async with livekit_model(address, capability) as model:
            worker = StockLiveKit(sender, model, load_config(), FixtureKnowledge(), [mcp_tool],
                                  tracker.append, lambda *call: callbacks.append(call))
            try:
                transcript.extend(await worker.start())
                for text, _ in turns:
                    tracker.append({"event": "user", "text": text})
                    transcript.extend(await worker.turn(text))
            finally:
                await worker.aclose()

    if len(requests) != len(outputs) or transcript != [event["text"] for event in tracker if event["event"] == "bot"]:
        raise ValueError(f"{slug} lost a native request or tracker utterance")
    for request, item in zip(requests, outputs, strict=True):
        if (request.get("model"), request.get("reasoning", {}).get("effort"), request.get("store"),
                request.get("parallel_tool_calls")) != (MODEL, REASONING_EFFORT, False, False):
            raise ValueError(f"{slug} changed the LiveKit Responses settings")
        if {"max_output_tokens", "previous_response_id"} & request.keys():
            raise ValueError(f"{slug} added a completion cap or remote continuation state")
        if item["type"] == "function_call" and item["name"] not in {tool["name"] for tool in request["tools"]}:
            raise ValueError(f"{slug} advertised the wrong specialist tools")
    expected = [(item["call_id"], item["name"], json.loads(item["arguments"]))
                for item in outputs if item["type"] == "function_call"]
    if [call[:3] for call in callbacks] != expected or any(call[4] for call in callbacks):
        raise ValueError(f"{slug} changed native tool callbacks")
    history = requests[-1]["input"]
    replay = {item["call_id"]: item["output"] for item in history if item.get("type") == "function_call_output"}
    for call_id, name, arguments, result, _ in callbacks:
        if replay.get(call_id) != result:
            raise ValueError(f"{slug} changed the replayed result of {name}")
        if not any(item.get("type") == "function_call" and item.get("call_id") == call_id
                   and item.get("name") == name and json.loads(item["arguments"]) == arguments for item in history):
            raise ValueError(f"{slug} lost a replayed tool call")

    if slug == "wrong_order_item_focus":
        fallback = requests[-1]
        user_items = [entry for entry in fallback["input"] if entry.get("role") == "user"]
        if fallback.get("tool_choice") != "none" or fallback.get("tools") or len(user_items) != 1:
            raise ValueError("LiveKit did not finalize the silent turn with its original user input and no tools")
        if transcript[-1] != turns[0][1][-1]:
            raise ValueError("LiveKit lost the native recovery reply")

    if slug == "esim_then_physical_change_mind":
        block = next(index for index, event in enumerate(tracker) if event.get("tool_name") == "block_sim")
        confirmation = next(index for index, event in enumerate(tracker)
                            if event["event"] == "user" and event["text"] == turns[1][0])
        if confirmation >= block or "yes" in transcript or requests[-2].get("tools"):
            raise ValueError("SIM consent did not run as a separate, tool-free classification")
    return {"scenario": slug, "requests": len(requests), "callbacks": len(callbacks),
            "tracker_events": len(tracker), "tracker_sha256": sha256(json.dumps(tracker).encode()).hexdigest()}


async def qualify():
    return {"profile": "livekit", "provider_calls": 0,
            "scope": "native stock policy fixture", "samples": [
                await asyncio.wait_for(exercise(slug, turns), timeout=30) for slug, turns in SAMPLES.items()
            ]}


if __name__ == "__main__":
    print(json.dumps(asyncio.run(qualify()), indent=2))
