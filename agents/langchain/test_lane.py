"""Provider-free native SDK controls using the pinned stock domain policy."""

from contextlib import asynccontextmanager
from hashlib import sha256
import asyncio
import json
from pathlib import Path
import secrets
import unittest
import socket

import uvicorn
from langgraph_native.knowledge import Chunk, KnowledgeIndex

import httpx

from .langchain_lane import create_lane, lane_model
from .mcp_tools import load_mock_tools
from .reference_inputs import REFERENCE_HEAD, ROOT, reference_scenarios
from shared_mcp_server.server import app as mock_server, authenticated_http_app


CARD = {"card_id": "VISA_001"}
ORDER = {"order_id": "ORD-20260628-001"}
SIM = "sim_flow_device_order_tangent"

# Only the model's choices are scripted. The SDK, tools, consent decisions, state
# commits, tracker, document ranking, and mock MCP server run their real code.
SAMPLES = {
    "bill_inquiry_happy_path": (
        ("How much is my current phone bill, and when is it due?", (
            ("transfer_to_bill_inquiry", {}), ("get_current_bill", {}),
            ("finish_task", {}, "Your June bill is $142.50, due July 15."), (None, {}, ""),
        )),
    ),
    "order_status_happy_path": (
        ("When is my Galaxy Watch arriving?", (
            ("transfer_to_order_status", {}), ("get_orders", {}), ("get_order_details", ORDER),
            ("finish_task", {}, "Your Galaxy Watch is being prepared for shipment."), (None, {}, ""),
        )),
    ),
    "damaged_card_happy_path": (
        ("My dog chewed my River Visa. I need a replacement.", (
            ("transfer_to_card_replace", {}), ("check_account_eligibility", {}),
            ("record_reason", {"reason": "damaged"}), ("choose_card", {}), ("get_customer_cards", {}),
            ("select_card", CARD), ("check_card_eligibility", CARD),
            ("check_damaged_replacement_scope", CARD), (None, {}, "Who needs a replacement?"),
        )),
        ("Only for me.", (
            ("transfer_to_card_replace", {}), ("record_replace_target", {"target": "customer"}),
            ("check_wallet_eligibility_and_status", CARD), ("provision_digital_wallet", CARD),
        )),
        ("Apple Pay", (
            ("check_rush_shipping_eligibility", CARD), (None, {}, "Would you like rush or standard shipping?"),
        )),
        ("Standard shipping", (
            ("transfer_to_card_replace", {}), ("record_shipping_type", {"shipping_type": "standard"}),
            ("process_card_replacement", {**CARD, "shipping_type": "standard"}),
        )),
        ("Yes.", (
            ("finish_task", {}, "Your replacement was ordered. Order ID RPL-2026-001843."), (None, {}, ""),
        )),
    ),
    SIM: (
        ("My phone was stolen yesterday. Can you block the old SIM?", (
            ("transfer_to_sim_management", {}), ("record_incident", {"reason": "stolen"}), ("start_block_sim", {}),
        )),
        ("Yes, please block it.", ((None, {}, "Would you like a replacement SIM?"),)),
        ("By the way, has my Galaxy Watch shipped?", (
            ("transfer_to_sim_management", {}), ("transfer_back", {}),
            ("transfer_to_order_status", {}), ("get_orders", {}), ("get_order_details", ORDER),
            ("finish_task", {}, "It is still being prepared for shipment."),
        )),
        ("Yes, let's get back to the SIM.", (
            ("search_knowledge", {"query": "Blocking a SIM and an in-transit replacement"}),
            (None, {}, "Would you like a physical SIM or an eSIM?"),
        )),
        ("An eSIM, please.", (
            ("transfer_to_sim_management", {}), ("record_sim_type", {"sim_type": "esim"}), ("order_replacement_sim", {}),
        )),
        ("Yes, order the eSIM.", (
            ("finish_task", {}, "Your eSIM was ordered. The order ID is ORD-20260702-005."), (None, {}, ""),
        )),
        ("What was the delivery address for the Watch again?", (
            ("transfer_to_order_status", {}), ("get_orders", {}), ("get_order_details", ORDER),
            ("finish_task", {}, "The delivery address is Bahnhofstrasse 42, 8001 Zürich."), (None, {}, ""),
        )),
    ),
}

PORT = 1
USAGE = {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28}


def vector(text):
    if "Blocking a SIM and an in-transit replacement" in text:
        return [1.0, 0.0, 0.0]
    if "ANTARCTICA_SIM_FREEZE" in text:
        return [0.4, 0.8, 0.0]
    return [0.0, 0.0, 1.0]


async def prepare_knowledge(client, origin, capability, chunks):
    async def embed(texts):
        response = await client.post(
            origin + "/embeddings",
            headers={"authorization": f"Bearer {capability}"},
            json={"model": "text-embedding-3-large", "input": texts},
        )
        response.raise_for_status()
        return [item["embedding"] for item in response.json()["data"]]

    class Embeddings:
        async def embed_query(self, conversation_id, query):
            value, = await embed([query])
            return value

    return KnowledgeIndex(Embeddings(), chunks, await embed([chunk.text for chunk in chunks]))


@asynccontextmanager
async def mock_mcp():
    capability = secrets.token_hex(24)
    with socket.socket() as owned:
        owned.bind(("127.0.0.1", 0))
        owned.listen()
        address = owned.getsockname()
        server = uvicorn.Server(uvicorn.Config(
            authenticated_http_app(mock_server, capability), lifespan="on", access_log=False, log_level="warning",
        ))
        task = asyncio.create_task(server.serve(sockets=[owned]))
        try:
            async with asyncio.timeout(8):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("The mock MCP server stopped during startup")
                    await asyncio.sleep(0.01)
            yield await load_mock_tools(f"http://127.0.0.1:{address[1]}/mcp/", capability)
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=8)


class NativeStockSample(unittest.IsolatedAsyncioTestCase):
    async def test_native_billing_order_card_and_sim_resume(self):
        export = json.loads(Path(self.chunks_path).read_bytes())
        chunks = [Chunk.model_validate(row) for row in export["chunks"]]
        async with mock_mcp() as mock_tools:
            for slug, turns in SAMPLES.items():
                with self.subTest(slug=slug):
                    await self.run_sample(slug, turns, chunks, mock_tools)

    async def run_sample(self, slug, turns, chunks, mock_tools):
        requests, retrieval, sessions, usage, replies = [], [], {}, [], []
        expected = []

        async def model_response(request):
            body = json.loads(request.content)
            self.assertEqual(request.url.path, "/v1/chat/completions")
            self.assertEqual(body["model"], "gpt-5.2")
            self.assertEqual(body["reasoning_effort"], "none")
            self.assertFalse(body["parallel_tool_calls"])
            self.assertNotIn("max_completion_tokens", body)
            self.assertNotIn("max_tokens", body)
            calls = {tool["function"]["name"] for tool in body["tools"]}
            if not expected:
                self.fail(f"{slug}: unexpected model call {len(requests)} with visible tools {sorted(calls)}")
            name, arguments, *spoken = expected.pop(0)
            for message in body["messages"]:
                if message.get("tool_calls"):
                    for call in message["tool_calls"]:
                        self.assertTrue(any(item.get("tool_call_id") == call["id"]
                                            for item in body["messages"]))
            index = len(requests)
            requests.append({"name": name, "arguments": arguments, "tools": sorted(calls)})
            message = {"role": "assistant", "content": spoken[0] if spoken else ""}
            if name is not None:
                self.assertIn(name, calls)
                message["tool_calls"] = [{
                    "id": f"sample-{index}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }]
            return httpx.Response(200, json={
                "id": f"sample-completion-{index}", "object": "chat.completion", "created": 0,
                "model": "gpt-5.2", "usage": USAGE, "choices": [{
                    "index": 0, "message": message, "finish_reason": "tool_calls" if name else "stop",
                }],
            })

        async def embeddings(request):
            body = json.loads(request.content)
            self.assertEqual(request.url.path, "/v1/embeddings")
            self.assertEqual(body["model"], "text-embedding-3-large")
            retrieval.append(len(body["input"]))
            return httpx.Response(200, json={
                "model": body["model"],
                "data": [{"index": index, "embedding": vector(text)}
                         for index, text in enumerate(body["input"])],
            })

        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(model_response), trust_env=False) as agent,
            httpx.AsyncClient(transport=httpx.MockTransport(embeddings), trust_env=False) as embedding,
        ):
            origin = f"http://127.0.0.1:{PORT}/v1"
            knowledge = await prepare_knowledge(embedding, origin, "fixture-retrieval", chunks)
            app = create_lane(
                lane_model(origin, "fixture-agent", agent), knowledge, mock_tools,
                on_usage=lambda sender, response, node: usage.append(response.usage_metadata),
                engine_tokens=lambda _: {}, on_session=sessions.__setitem__,
            )
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://fixture",
            ) as client:
                async def turn(text, sender="sample"):
                    return await client.post("/webhooks/rest/webhook", json={"sender": sender, "message": text})

                self.assertTrue((await turn("/session_start")).json())
                self.assertEqual((await turn("/session_start", "other")).status_code, 409)
                for text, steps in turns:
                    expected.extend(steps)
                    reply = await turn(text)
                    self.assertEqual(reply.status_code, 200)
                    self.assertFalse(expected)
                    self.assertTrue(reply.json())
                    replies.append([item["text"] for item in reply.json()])
                response = await client.get("/conversations/sample/tracker")
                tracker = response.json()["events"]

        worker = sessions["sample"]
        self.assertTrue(worker.closed)
        native = [row for row in worker.trace if row["origin"] == "langchain.tool_result"]
        self.assertEqual(
            [row["call_id"] for row in native],
            [f"sample-{index}" for index, row in enumerate(requests) if row["name"]],
        )
        self.assertEqual(len(requests), len(usage))
        self.assertEqual(retrieval, [len(chunks), 1] if slug == SIM else [len(chunks)])
        self.check_tracker(slug, tracker, worker.trace)
        self.receipt["samples"][slug] = {
            "calls": len(requests), "retrieval": retrieval, "tracker": tracker, "replies": replies,
            "native_trace": worker.trace, "usage": usage, "closed": worker.closed,
        }

    def check_tracker(self, slug, tracker, trace):
        calls = [event for event in tracker if event["event"] == "tool_executed"]
        memory = {event["key"]: event["value"] for event in tracker if event["event"] == "memory_set"}
        lifecycle = [(event["event"], event.get("skill_id")) for event in tracker
                     if event["event"].startswith("skill_")]
        if slug == "bill_inquiry_happy_path":
            bill, = [item for item in calls if item["tool_name"] == "get_current_bill"]
            self.assertEqual(bill["source"], "mcp")
            self.assertEqual(bill["mcp_server"], "mock_tools")
            self.assertFalse(bill["is_error"])
            self.assertIn("142.5", bill["result"])
            self.assertIn(("skill_completed", "bill_inquiry"), lifecycle)
        elif slug == "order_status_happy_path":
            detail, = [item for item in calls if item["tool_name"] == "get_order_details"]
            self.assertEqual(detail["arguments"], ORDER)
            self.assertFalse(detail["is_error"])
            self.assertIn(("skill_completed", "order_status"), lifecycle)
        elif slug == "damaged_card_happy_path":
            self.assertIs(memory["card_replace.wallet_provisioned"], True)
            self.assertEqual(memory["card_replace.wallet_provider"], "apple_pay")
            self.assertIs(memory["card_replace.replacement_ordered"], True)
            self.assertNotIn("card_replace.fraud_reported", memory)
            for tool in ("provision_digital_wallet", "process_card_replacement"):
                row, = [item for item in trace if item.get("name") == tool]
                self.assertEqual(json.loads(row["result"]), {"status": "awaiting_customer"})
                self.assertTrue(any(item["origin"] == "reference.continuation"
                                    and item["call_id"] == row["call_id"] for item in trace))
            self.assertEqual(lifecycle, [
                ("skill_activated", "card_replace"), ("skill_activated", "card_disambiguate"),
                ("skill_completed", "card_disambiguate"), ("skill_completed", "card_replace"),
            ])
        else:
            self.assertIs(memory["sim_management.replacement_ordered"], True)
            self.assertIn(("skill_completed", "builtin_continue_interrupted"), lifecycle)
            self.assertEqual(lifecycle.count(("skill_activated", "sim_management")), 1)
            self.assertEqual(lifecycle.count(("skill_completed", "order_status")), 2)

    @classmethod
    def setUpClass(cls):
        import os

        cls.chunks_path = os.environ.get("RASA_LANGCHAIN_FIXTURE_CHUNKS")
        if cls.chunks_path is None:
            raise unittest.SkipTest("The fixture needs the frozen offline chunk export")
        cls.output = os.environ.get("RASA_LANGCHAIN_FIXTURE_RECEIPT")
        cls.receipt = {"provider_calls": 0, "reference": REFERENCE_HEAD, "samples": {}}
        digest = sha256(Path(cls.chunks_path).read_bytes()).hexdigest()
        if digest != "9219a5d4e712474c0a90659b0b34deaca70449d47ad893fba0215a6a5fdca3e2":
            raise ValueError("Expected the frozen chunk export")
        cls.receipt["chunk_export_sha256"] = digest

    @classmethod
    def tearDownClass(cls):
        if cls.output:
            with Path(cls.output).open("x", encoding="utf-8") as out:
                json.dump(cls.receipt, out, indent=2)
                out.write("\n")


class StockCoverage(unittest.TestCase):
    def test_all_stock_inputs_and_assertion_kinds(self):
        import yaml

        reference = reference_scenarios()
        kinds = set()
        skills = set()
        stock_scenarios = {}
        for scenario in reference.values():
            path = scenario.path
            stock = yaml.safe_load((ROOT / path).read_bytes())["scenario"]
            self.assertEqual(set(stock), {"name", "simulation_context", "goals"})
            assertions = stock["goals"]["assertions"]
            scenario_kinds = set()
            for assertion in assertions:
                for step in (assertion, *assertion.get("sequencing", ())):
                    scenario_kinds.update(step)
                    for key in ("skill_activated", "skill_completed", "skill_cancelled"):
                        if key in step:
                            skills.add(step[key]["skill_id"])
            kinds.update(scenario_kinds)
            stock_scenarios[Path(path).stem] = scenario_kinds
        self.assertEqual(len(stock_scenarios), 31)
        self.assertEqual(kinds, {"tool_executed", "memory_was_set", "memory_was_not_set",
                                "skill_activated", "skill_completed", "skill_cancelled", "sequencing", "bot_uttered"})
        self.assertEqual(skills, {
            "bill_inquiry", "builtin_continue_interrupted", "card_advisory",
            "card_disambiguate", "card_replace", "order_status", "sim_management",
        })
        self.assertEqual(sum("memory_was_not_set" in kinds for kinds in stock_scenarios.values()), 27)
