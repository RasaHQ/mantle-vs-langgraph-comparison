"""Provider-free stock-policy sample at the Pipecat evaluator HTTP boundary."""

import argparse
import asyncio
from contextlib import AsyncExitStack
from hashlib import sha256
from importlib import metadata
import json
import os
import sys
from pathlib import Path
from secrets import token_hex

from .evaluator_transport import create_app
from .fixture_stream import USAGE, event_stream
from .fixture_network import control_server, deny_other_sockets, listener, wait_for_server
from .qualify_score import SCENARIO as SCORE_SAMPLE
from .reference_inputs import REFERENCE_HEAD, reference_scenarios
from .worker import PipecatLane


REFERENCE_SAMPLES = {
    "bill_inquiry_happy_path": {
        "skill": "bill_inquiry",
        "turns": ("How much is my current phone bill, and when is it due?", "Thanks, that's all I needed."),
        "reply": "Your June mobile bill is $142.50, due July 15, 2026.",
        "tools": (("get_current_bill", {}),),
    },
    SCORE_SAMPLE: {
        "skill": "order_status",
        "turns": ("Hi, when is my Galaxy Watch arriving?", "Thanks, that's all I needed."),
        "reply": "Your Galaxy Watch order is being prepared for shipment.",
        "tools": (("get_orders", {}), ("get_order_details", {"order_id": "ORD-20260628-001"})),
    },
}


def step(name=None, args=None, text=""):
    return name, args or {}, text


SAMPLES = {
    **{
        slug: [(sample["turns"][0], (
            step("transfer_to_" + sample["skill"]),
            *(step(name, args) for name, args in sample["tools"]),
            step(text=sample["reply"]),
        )), (sample["turns"][1], (
            step("transfer_to_" + sample["skill"]), step("finish_task"), step(text="Goodbye."),
        ))]
        for slug, sample in REFERENCE_SAMPLES.items()
    },
    "damaged_card_happy_path": [
        ("My card is damaged. I need a replacement.", (
            step("transfer_to_card_replace"),
            step("check_account_eligibility"),
            step("record_reason", {"reason": "damaged"}),
            step("choose_card"),
            step("get_customer_cards"),
            step(text="Which card is damaged?"),
        )),
        ("The Visa.", (
            step("transfer_to_card_replace"), step("choose_card"),
            step("select_card", {"card_id": "VISA_001"}),
            step("check_card_eligibility", {"card_id": "VISA_001"}),
            step(text="I found the card and checked that it can be replaced."),
        )),
    ],
    "esim_then_physical_change_mind": [
        ("My phone was stolen.", (
            step("transfer_to_sim_management"),
            step("record_incident", {"reason": "stolen"}),
            step("start_block_sim"),
        )),
        ("Please go ahead and block it.", (
            step(text="yes"),
            step("search_knowledge", {"query": "How does blocking a SIM affect a physical replacement?"}),
            step(text="The old SIM is blocked."),
        )),
    ],
}


def response_events(index, name, arguments, text, *, truncate=False):
    source = event_stream(1 if name else 2).decode()
    events = []
    for record in source.strip().split("\n\n"):
        event = json.loads(record.split("\ndata: ", 1)[1])
        output = event.get("item")
        if event["type"] == "response.completed":
            if truncate:
                continue
            response = event["response"]
            response["id"] = f"resp_{index}"
            response["usage"]["input_tokens_details"]["cached_tokens"] = 3
            output, = response["output"]
        if name:
            call_id = f"call_{index}"
            if output:
                output.update(id=f"fc_{index}", call_id=call_id, name=name)
                if output["status"] == "completed":
                    output["arguments"] = json.dumps(arguments)
            if event["type"] == "response.function_call_arguments.done":
                event.update(item_id=f"fc_{index}", name=name, arguments=json.dumps(arguments))
        else:
            if output:
                output["id"] = f"msg_{index}"
                for part in output["content"]:
                    part["text"] = text
            if event["type"] == "response.output_text.delta":
                event.update(item_id=f"msg_{index}", delta=text)
        events.append(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n")
    return "".join(events)


class EvaluatorFixture:
    """Return scripted simulator and judge responses through separate role capabilities."""

    def __init__(self):
        self.caps = {role: token_hex(24) for role in ("simulator", "judge")}
        self.roles = {role: [] for role in self.caps}
        self.errors = []

    async def reply(self, request):
        from starlette.responses import JSONResponse

        role = next((role for role, cap in self.caps.items()
                     if request.headers.get("authorization") == f"Bearer {cap}"), None)
        body = await request.json()
        if (role is None or body.get("model") != "gpt-5.1"
                or body.get("reasoning_effort") != "none" or body.get("stream") is True
                or len(self.roles[role]) >= 2):
            self.errors.append("Evaluator request differed from the fixture")
            return JSONResponse({"error": "Unexpected evaluator request"}, status_code=400)
        index = len(self.roles[role])
        if role == "simulator":
            message = REFERENCE_SAMPLES[SCORE_SAMPLE]["turns"][index]
            content = {"message": message, "done": index == 1}
        else:
            (message,) = body["messages"]
            prompt = message["content"]
            if prompt.startswith("You are evaluating whether"):
                content = {"criteria": [
                    {"criterion_index": i, "verdict": "passed", "reasoning": "Scripted fixture."}
                    for i in range(1, 5)
                ]}
            elif prompt.startswith("You are an expert evaluator"):
                content = {
                    "scale_metrics": {metric: {"score": 5, "reasoning": "Scripted fixture."}
                                      for metric in ("helpfulness", "repair_quality", "coherence", "tone")},
                    "binary_metrics": {"task_completion": {"passed": True, "reasoning": "Scripted fixture."}},
                    "summary": "Provider-free scripted qualification.",
                }
            else:
                self.errors.append("Unknown judge prompt")
                return JSONResponse({"error": "Unexpected judge prompt"}, status_code=400)
        self.roles[role].append({"model": "gpt-5.1", "reasoning_effort": "none"})
        return JSONResponse({
            "id": f"fixture-{role}-{index}", "object": "chat.completion", "created": 0,
            "model": "gpt-5.1", "usage": {"prompt_tokens": 20, "completion_tokens": 8, "total_tokens": 28},
            "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(content)},
                         "finish_reason": "stop"}],
        })


async def run(receipt, evaluator_python=None, result_root=None):
    allowed = set()
    deny_other_sockets(allowed)
    import httpx
    from loguru import logger
    from openai import AsyncOpenAI
    from starlette.applications import Starlette
    from starlette.responses import Response
    from starlette.routing import Route

    from langgraph_native.config import DATA_DIR, load_config
    from langgraph_native.knowledge import KnowledgeIndex, load_chunks
    from langgraph_native.service import _bill_tools
    from shared_mcp_server.server import app as mock_server, BearerAuthMiddleware

    logger.remove()
    logger.add(sys.stderr, level="ERROR")
    fixture_key = token_hex(24)
    requests, retrieval, errors = [], [], []
    expected = []
    scorer = EvaluatorFixture() if evaluator_python else None
    stock_scenarios = {slug: scenario.digest for slug, scenario in reference_scenarios().items()}
    receipt.update(reference_head=REFERENCE_HEAD, scenario_count=len(stock_scenarios),
                   scenarios={}, agent_requests=requests, retrieval_requests=retrieval, errors=errors)

    async def respond(request):
        body = await request.json()
        if request.headers.get("Authorization") != f"Bearer {fixture_key}" or not expected:
            errors.append("unexpected request")
            return Response(status_code=403)
        name, arguments, text, truncate = expected.pop(0)
        tools = {tool["name"]: tool["parameters"] for tool in body.get("tools", [])}
        if ((body.get("model"), body.get("reasoning", {}).get("effort"), body.get("stream"),
             body.get("parallel_tool_calls"), body.get("store")) != ("gpt-5.2", "none", True, False, False)
                or {"max_output_tokens", "previous_response_id"} & body.keys()
                or (name and not set(arguments) <= tools.get(name, {}).get("properties", {}).keys())
                or (name and name not in tools)):
            errors.append({"settings_or_tool_mismatch": name, "visible_tools": list(tools)})
            return Response(status_code=422)
        calls = [item["call_id"] for item in body["input"] if item.get("type") == "function_call"]
        results = [item["call_id"] for item in body["input"] if item.get("type") == "function_call_output"]
        if calls != results:
            errors.append("unpaired tool replay")
            return Response(status_code=422)
        index = len(requests)
        requests.append({"tool": name, "call_id": f"call_{index}" if name else None,
                         "replayed_calls": calls, "usage_known": not truncate})
        return Response(response_events(index, name, arguments, text, truncate=truncate),
                        media_type="text/event-stream")

    class Embeddings:
        async def embed_query(self, conversation_id, text):
            retrieval.append({"sender": conversation_id, "query_sha256": sha256(text.encode()).hexdigest()})
            return [1.0, 0.0]

    chunks = load_chunks(DATA_DIR / "references")
    knowledge = KnowledgeIndex(Embeddings(), chunks, [[1.0, 0.0]] * len(chunks))
    with listener() as gateway_socket, listener() as mcp_socket:
        allowed.update((gateway_socket.getsockname(), mcp_socket.getsockname()))
        url = f"http://127.0.0.1:{gateway_socket.getsockname()[1]}/v1/"
        config = load_config().model_copy(update={
            "mcp_server_url": f"http://127.0.0.1:{mcp_socket.getsockname()[1]}/mcp/",
            "mcp_token": fixture_key,
        })
        routes = [Route("/v1/responses", respond, methods=["POST"])]
        if scorer:
            routes.append(Route("/v1/chat/completions", scorer.reply, methods=["POST"]))
        gateway = Starlette(routes=routes)
        async with AsyncExitStack() as stack:
            servers = [
                (stack.enter_context(control_server(gateway)), gateway_socket),
                (stack.enter_context(control_server(BearerAuthMiddleware(
                    mock_server.streamable_http_app(), fixture_key,
                ))), mcp_socket),
            ]
            tasks = [asyncio.create_task(server.serve(sockets=[sock])) for server, sock in servers]
            try:
                for (server, _), task in zip(servers, tasks):
                    await wait_for_server(server, task)
                tools = await _bill_tools(config)
                if not tools:
                    raise ValueError("Canonical billing MCP tools failed to bind")
                http = await stack.enter_async_context(httpx.AsyncClient(trust_env=False, follow_redirects=False))
                client = await stack.enter_async_context(AsyncOpenAI(
                    api_key=fixture_key, base_url=url, http_client=http, max_retries=0, timeout=30,
                ))
                for slug, turns in SAMPLES.items():
                    receipt["scenarios"][slug] = await drive(
                        slug, turns, client, fixture_key, config, knowledge, tools,
                        expected, requests, stock_scenarios[slug],
                    )
                if scorer:
                    receipt["joined"] = await score_one(
                        evaluator_python, result_root, client, fixture_key, config, knowledge,
                        tools, expected, gateway_socket.getsockname()[1], scorer,
                    )
                receipt["fault"] = await drive(
                    "fault", [
                        ("Hello", (step(text="How can I help?"),)),
                        ("Could you tell me more?", (step(text="This uncommitted delta must be discarded."),)),
                    ],
                    client, fixture_key, config, knowledge, tools, expected, requests, None,
                )
            finally:
                for server, _ in servers:
                    server.should_exit = True
                await asyncio.wait_for(asyncio.gather(*tasks), 10)
    if expected or errors or [row["sender"] for row in retrieval] != ["esim_then_physical_change_mind"]:
        raise ValueError("Fixture routes or role accounting differ from the registered sample")


async def drive(slug, turns, client, key, config, knowledge, tools, expected, requests, digest):
    import httpx

    lanes, usage, completed = {}, [], []
    offset = len(requests)

    def session(sender, observe):
        lane = PipecatLane(sender, client=client, capability=key, config=config, knowledge=knowledge,
                           mcp_tools=tools, observe=observe, on_usage=usage.append,
                           on_response=completed.append)
        lanes[sender] = lane
        return lane

    app = create_app("pipecat", session, lambda _: {"generations": len(usage)}, single_conversation=True)
    path = "/webhooks/rest/webhook"
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app, raise_app_exceptions=slug != "fault"),
                                     base_url="http://fixture") as evaluator:
            status = await evaluator.get("/status")
            if status.json()["engine_version"] != "pipecat":
                raise ValueError("Unexpected Pipecat engine identity")
            greeting = await evaluator.post(path, json={"sender": slug, "message": "/session_start"})
            greeting.raise_for_status()
            if (await evaluator.post(path, json={"sender": slug + "-other", "message": "hello"})).status_code != 409:
                raise ValueError("Pipecat lane admitted a second sender")
            for index, (user, steps) in enumerate(turns):
                truncate = slug == "fault" and index == len(turns) - 1
                expected.extend((*row, truncate) for row in steps)
                response = await evaluator.post(path, json={"sender": slug, "message": user})
                if truncate:
                    if response.status_code != 500:
                        raise ValueError("Truncated Pipecat result escaped the worker")
                    continue
                response.raise_for_status()
                if not response.json():
                    raise ValueError("Pipecat sample returned no reply or deterministic prompt")
            raw = await evaluator.get(f"/conversations/{slug}/tracker")
            raw.raise_for_status()
            events = raw.json()["events"]

    lane = lanes[slug]
    task = lane.engine.runner_task
    if not lane.engine.closed or task is None or not task.done() or task.cancelled():
        raise ValueError("Native PipelineWorker did not reap")
    if requests[offset]["replayed_calls"]:
        raise ValueError("Previous sender history leaked into a new Pipecat lane")
    known = sum(row["usage_known"] for row in requests[offset:])
    if (len(completed) != len(usage) or len(usage) != known or
            any((row.total_tokens, row.cache_read_input_tokens) != (USAGE["total_tokens"], 3) for row in usage)):
        raise ValueError("Native terminal usage did not match the synthetic gateway")
    if slug == "fault" and len([event for event in events if event["event"] == "bot"]) != 2:
        raise ValueError("Fault did not preserve committed output and suppress the truncated reply")
    return {"scenario_sha256": digest, "generations": len(usage), "shutdown": True,
            "tool_events": [event["tool_name"] for event in events if event["event"] == "tool_executed"],
            "memory_keys": [event["key"] for event in events if event["event"] == "memory_set"]}


async def score_one(evaluator_python, result_root, client, key, config, knowledge,
                    tools, expected, gateway_port, scorer):
    from .worker import create_pipecat_app
    from langgraph_native.usage import UsageLedger

    sessions = []
    original = SAMPLES[SCORE_SAMPLE]
    expected.extend((*row, False) for _, steps in original for row in steps)
    ledger = UsageLedger()
    app = create_pipecat_app(client=client, capability=key, config=config, knowledge=knowledge,
                             mcp_tools=tools, ledger=ledger, sessions=sessions, admit=lambda _: None)
    with listener() as sock, control_server(app) as server:
        worker = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            await wait_for_server(server, worker)
            process = await asyncio.create_subprocess_exec(
                evaluator_python, "-B", "-m", "agents.pipecat.qualify_score",
                env={"PATH": "/usr/bin:/bin", "LITELLM_LOCAL_MODEL_COST_MAP": "True"},
                stdin=asyncio.subprocess.PIPE,
            )
            payload = {"worker_port": sock.getsockname()[1], "gateway_port": gateway_port,
                       "results": str(result_root),
                       **{role: scorer.caps[role] for role in ("simulator", "judge")}}
            try:
                await asyncio.wait_for(process.communicate(json.dumps(payload).encode()), 90)
            finally:
                if process.returncode is None:
                    process.kill()
                    await process.wait()
            if process.returncode:
                raise RuntimeError("The stock Pipecat sample scorer failed")
        finally:
            server.should_exit = True
            await asyncio.wait_for(worker, 10)
    row = json.loads((result_root / "attempt.json").read_bytes())
    if (expected or scorer.errors or len(sessions) != 1
            or not sessions[0].engine.closed or row["engine"] != "pipecat"
            or len(scorer.roles["simulator"]) != len(original) or len(scorer.roles["judge"]) != 2):
        raise ValueError("The stock fixture did not match the joined Pipecat sample")
    artifact = result_root / row["artifact"]
    if sha256(artifact.read_bytes()).hexdigest() != row["artifact_sha256"]:
        raise ValueError("Original Pipecat score digest differed")
    raw = json.loads(artifact.read_bytes())
    if raw["eval_passed"] is not True or any(not item["passed"] for item in raw["assertions"] + raw["criteria"]):
        raise ValueError("The stock scorer did not pass the joined sample")
    return {"artifact": artifact.relative_to(result_root).as_posix(), "artifact_sha256": row["artifact_sha256"],
            "engine": row["engine"], "engine_registration_commit": row["engine_registration_commit"],
            "assertions": len(raw["assertions"]), "criteria": len(raw["criteria"]),
            "role_requests": {role: len(scorer.roles[role]) for role in ("simulator", "judge")}}



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, required=True)
    parser.add_argument("--evaluator-python", type=Path)
    args = parser.parse_args()
    if args.evaluator_python and (not args.evaluator_python.is_absolute() or
                                  not os.access(args.evaluator_python, os.X_OK)):
        parser.error("--evaluator-python must be an absolute pinned executable")
    if not args.receipt.is_absolute() or args.receipt.resolve() != args.receipt:
        parser.error("--receipt must be a fresh absolute path")
    receipt = {"profile": "pipecat", "provider_calls": 0, "status": "failed",
               "pipecat_version": metadata.version("pipecat-ai")}
    if receipt["pipecat_version"] != "1.12.0":
        parser.error("Expected pipecat-ai==1.12.0")
    with args.receipt.open("x", encoding="utf-8") as output:
        try:
            asyncio.run(run(receipt, args.evaluator_python, args.receipt.with_suffix(".runs")))
            receipt["status"] = "passed"
        finally:
            output.write(json.dumps(receipt, indent=2) + "\n")


if __name__ == "__main__":
    main()
