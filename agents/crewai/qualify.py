"""Provider-free CrewAI exercise of the frozen order and knowledge scenario."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
import json
import os
from pathlib import Path
import sys
from threading import Thread

from .service import SenderBinding, crewai_stock_app
from .policy_bridge import ReferencePolicyRPC, RemoteReferencePolicy
from .reference_inputs import frozen_scenario

class LoopbackServer(ThreadingHTTPServer):
    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


SCENARIO = "unsupported_address_change"
SCRIPT = (
    ("When is my Galaxy Watch arriving?", (
        ("transfer_to_order_status", {}), ("get_orders", {}),
        ("get_order_details", {"order_id": "ORD-20260628-001"}),
        "Your Galaxy Watch is being prepared for shipment.",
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
)


def deny_network(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
        raise RuntimeError("The stock policy fixture denies network access")


async def policy_worker():
    sys.addaudithook(deny_network)
    from langchain_core.tools import StructuredTool
    from langgraph_native.config import DATA_DIR, load_config
    from langgraph_native.knowledge import KnowledgeIndex, load_chunks
    from shared_mcp_server.server import app as mock_mcp
    from agents.shared_policy import ReferencePolicy

    class FixtureEmbeddings:
        async def embed_query(self, sender, query):
            if query != "change an order delivery address":
                raise ValueError("Unexpected stock knowledge query")
            return [1.0]

    class RefuseClassifier:
        async def ainvoke(self, messages):
            raise ValueError("The stock order fixture has no confirmation")

    billing, = [tool for tool in await mock_mcp.list_tools() if tool.name == "get_current_bill"]

    async def unused_bill(**arguments):
        raise ValueError("The stock order fixture does not call billing")

    bill = StructuredTool.from_function(coroutine=unused_bill, name=billing.name,
                                       description=billing.description, args_schema=billing.inputSchema)
    chunks = load_chunks(DATA_DIR / "references")
    knowledge = KnowledgeIndex(FixtureEmbeddings(), chunks, [[1.0] for _ in chunks])
    config = load_config()
    rpc = ReferencePolicyRPC(
        lambda sender, observe, note: ReferencePolicy(
            sender, config, knowledge, [bill], RefuseClassifier(), observe, note=note,
        ), "stock-order-fixture",
    )
    while line := sys.stdin.buffer.readline():
        response = await rpc.dispatch(json.loads(line))
        print(json.dumps(response, allow_nan=False), flush=True)


async def exercise(app, plan):
    import httpx

    sender = "stock-order-fixture"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://fixture") as client:
        for text, sequence in (("/session_start", ()), *SCRIPT):
            plan.extend(sequence)
            response = await client.post("/webhooks/rest/webhook", json={"sender": sender, "message": text})
            response.raise_for_status()
            replies = response.json()
            if sequence and (not replies or replies[-1]["text"] != sequence[-1]):
                raise ValueError("Evaluator route did not return the final native answer")
            if plan:
                raise ValueError("CrewAI did not complete the fixture's native step sequence")
        tracker = await client.get(f"/conversations/{sender}/tracker")
        tracker.raise_for_status()
    return tracker.json()


async def qualify(policy_python, tracker_output):
    plan, requests, observations = [], [], []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            self.connection.settimeout(5)
            size = int(self.headers.get("Content-Length", "0"))
            if self.path != "/v1/chat/completions" or not plan or not 0 < size < 1_000_000:
                self.send_error(400)
                return
            body = json.loads(self.rfile.read(size))
            step = plan.pop(0)
            index = len(requests) + 1
            tools = {item["function"]["name"]: item["function"]["parameters"]
                     for item in body.get("tools", [])}
            if isinstance(step, tuple):
                name, arguments = step
                if name not in tools or set(arguments) - set(tools[name].get("properties", {})):
                    self.send_error(422, f"Missing reference binding for {name}")
                    return
                finish = "tool_calls"
                message = {"role": "assistant", "content": None, "tool_calls": [{
                    "id": f"call_fixture_{index}", "type": "function",
                    "function": {"name": name, "arguments": json.dumps(arguments)},
                }]}
            else:
                finish = "stop"
                message = {"role": "assistant", "content": step}
            requests.append({"step": step, "tools": sorted(tools), "messages": body["messages"]})
            payload = json.dumps({
                "id": f"stock-fixture-{index}", "created": 1, "model": "gpt-5.2",
                "object": "chat.completion", "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28,
                          "prompt_tokens_details": {"cached_tokens": 2}},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    with LoopbackServer(("127.0.0.1", 0), Handler) as server:
        environment = {**os.environ, "PYTHONPATH": str(Path.cwd() / "agents/langgraph_native")}
        child = await asyncio.create_subprocess_exec(
            str(policy_python), "-B", "-m", __spec__.name, "--policy-worker",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, env=environment,
        )

        def limit_network(event, args):
            if event in {"socket.connect", "socket.sendto"} and args[1] != server.server_address:
                raise RuntimeError("Socket activity outside the native fixture")
            if event == "socket.getaddrinfo" and args[0] not in {"127.0.0.1", None}:
                raise RuntimeError("Name lookup outside the native fixture")

        sys.addaudithook(limit_network)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()

        async def exchange(request):
            child.stdin.write(json.dumps(request).encode() + b"\n")
            await child.stdin.drain()
            return json.loads(await child.stdout.readline())

        async def close():
            child.stdin.close()
            if await asyncio.wait_for(child.wait(), 5) != 0:
                raise RuntimeError("Shared policy fixture exited unsuccessfully")

        def factory(sender, observe, note):
            return RemoteReferencePolicy(exchange, close, observe, note)

        @asynccontextmanager
        async def admit(sender):
            if sender != "stock-order-fixture":
                raise ValueError("Unexpected fixture conversation")
            yield SenderBinding(*binding, factory, observations.append)

        binding = f"http://127.0.0.1:{server.server_port}/v1", "fixture-only-stock-order"
        try:
            async with asyncio.timeout(30):
                app = crewai_stock_app(admit, lambda _: {"status": "not_found"})
                async with app.router.lifespan_context(app):
                    tracker = await exercise(app, plan)
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()
            server.shutdown()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError("Stock fixture server did not stop")

    events = tracker["events"]
    checks = {
        "activated": sum(e["event"] == "skill_activated" and e["skill_id"] == "order_status" for e in events) == 1,
        "completed": sum(e["event"] == "skill_completed" and e["skill_id"] == "order_status" for e in events) == 1,
        "orders_loaded": any(e["event"] == "memory_set" and e["key"] == "order_status.orders_loaded"
                             and e["value"] is True for e in events),
        "ordered_tools": [e["tool_name"] for e in events if e["event"] == "tool_executed"
                          and not e["is_error"] and not e["tool_name"].startswith("transfer_to_")
                          and e["tool_name"] != "finish_task"]
                         == ["get_orders", "get_order_details", "search_knowledge"],
        "details_arguments": any(e["event"] == "tool_executed" and e["tool_name"] == "get_order_details"
                                 and e["arguments"] == {"order_id": "ORD-20260628-001"} for e in events),
        "no_mutation": not any(e["event"] == "memory_set" and e["key"] in {
            "card_replace.replacement_ordered", "sim_management.replacement_ordered",
            "sim_management.sim_blocked",
        } for e in events),
        "knowledge_payload": any(e["event"] == "tool_executed" and e["tool_name"] == "search_knowledge"
                                 and "policies_faq.md" in e["result"] for e in events),
        "metered_fixture_responses": len(observations) == len(requests) == sum(len(seq) for _, seq in SCRIPT),
    }
    if not all(checks.values()):
        raise ValueError(f"Stock fixture failed: {checks}")
    encoded_tracker = json.dumps(tracker, sort_keys=True).encode()
    if tracker_output is not None:
        with tracker_output.open("xb") as file:
            file.write(encoded_tracker)
    source = frozen_scenario(SCENARIO)
    return {"profile": "crewai", "scope": "stock_policy_native_rest", "provider_calls": 0,
            "scenario": source.path, "scenario_sha256": source.digest, "checks": checks,
            "requests": len(requests), "fixture_cached_tokens": sum(
                row["usage"]["prompt_tokens_details"]["cached_tokens"] for row in observations
            ), "tracker_sha256": sha256(encoded_tracker).hexdigest()}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy-worker", action="store_true")
    parser.add_argument("--policy-python", type=Path)
    parser.add_argument("--tracker-output", type=Path)
    args = parser.parse_args()
    os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
    os.environ["OTEL_SDK_DISABLED"] = "true"
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    if args.policy_worker:
        asyncio.run(policy_worker())
    else:
        if args.policy_python is None or not args.policy_python.is_absolute():
            parser.error("an absolute --policy-python is required")
        print(json.dumps(asyncio.run(qualify(args.policy_python, args.tracker_output))))
