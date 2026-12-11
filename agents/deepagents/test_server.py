"""Check the multi-sender stock transport with a synthetic model."""

import asyncio
import json
import uuid

import httpx
from langchain_openai import ChatOpenAI
import pytest
from starlette.exceptions import HTTPException

from agents.deepagents.evaluator_transport import create_app
from agents.deepagents.server import check_sender, validate_binding
from agents.deepagents.session import StockDeepAgents
from agents.deepagents.test_session import Knowledge, billing_tool
from langgraph_native.config import load_config


def test_worker_binding_and_sender_refusals():
    keys = ["agent", "retrieval", "mcp"]
    binding = {role: {"port": 12000 + i, "capability": role * 24} for i, role in enumerate(keys)}
    binding["max_conversations"] = 93
    assert validate_binding(binding, 13000) == {("127.0.0.1", 12000 + i) for i in range(3)}
    with pytest.raises(ValueError, match="distinct"):
        validate_binding(binding, 12000)

    admitted = set()
    sender = f"sim-{uuid.uuid4()}"
    check_sender(sender, admitted, 1)
    with pytest.raises(HTTPException) as repeated:
        check_sender(sender, admitted, 1)
    assert repeated.value.status_code == 403
    with pytest.raises(HTTPException) as exhausted:
        check_sender(f"sim-{uuid.uuid4()}", admitted, 1)
    assert exhausted.value.status_code == 409


def test_fifteen_concurrent_senders_keep_native_history_and_tracker_separate():
    async def run():
        senders = [f"sim-{uuid.uuid4()}" for _ in range(15)]
        workers = {}
        admitted = set()
        blocked = asyncio.Event()
        entered = set()

        async def wire(request):
            messages = json.loads(request.content)["messages"]
            humans = [message["content"] for message in messages if message["role"] == "user"]
            sender = humans[-1].split()[0]
            assert all(message.startswith(sender) for message in humans)
            if len(humans) == 1:
                entered.add(sender)
                if len(entered) == len(senders):
                    blocked.set()
                await asyncio.wait_for(blocked.wait(), timeout=15)
            return httpx.Response(200, json={
                "id": f"reply-{sender}-{len(humans)}", "object": "chat.completion", "model": "gpt-5.2",
                "choices": [{"index": 0, "message": {"role": "assistant", "content": humans[-1]},
                             "finish_reason": "stop"}],
            })

        async with httpx.AsyncClient(transport=httpx.MockTransport(wire)) as http:
            model = ChatOpenAI(
                model="gpt-5.2", reasoning_effort="none", api_key="synthetic-capability",
                base_url="http://127.0.0.1/v1", http_async_client=http, max_retries=0,
            )

            def session(sender, observe):
                check_sender(sender, admitted, 15)
                worker = StockDeepAgents(
                    sender, model, load_config(), Knowledge(), [billing_tool()], observe, lambda *_: None,
                )
                workers[sender] = worker
                return worker

            app = create_app("deepagents", session, lambda _: {}, single_conversation=False)
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
            ) as client:
                status = (await client.get("/status")).json()
                assert status["engine_version"] == status["model_id"] == "deepagents"

                async def conversation(sender):
                    messages = ("/session_start", f"{sender} first", f"{sender} second")
                    for text in messages:
                        response = await client.post("/webhooks/rest/webhook", json={"sender": sender, "message": text})
                        assert response.is_success
                    tracker = (await client.get(f"/conversations/{sender}/tracker")).json()
                    turns = [event["text"] for event in tracker["events"] if event["event"] == "user"]
                    assert turns == list(messages[1:])

                await asyncio.gather(*(conversation(sender) for sender in senders))
            assert set(workers) == set(senders)
            assert len({id(worker.checkpointer) for worker in workers.values()}) == 15
            for worker in workers.values():
                assert worker.closed and await worker.checkpointer.aget_tuple(worker.settings) is None

    asyncio.run(run())
