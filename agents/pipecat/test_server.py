"""Check the stock launcher's 15 concurrent clients without provider egress."""

import asyncio

import httpx
from langchain_core.tools import StructuredTool
from langgraph_native.config import load_config
from langgraph_native.usage import UsageLedger
from openai import AsyncOpenAI
import pytest

from agents.pipecat.qualify import response_events
from agents.pipecat.server import route
from agents.pipecat.worker import create_pipecat_app


def test_server_routes_refuse_provider_origins():
    with pytest.raises(ValueError, match="loopback"):
        route({"url": "https://api.openai.com/v1", "capability": "synthetic-capability-only"}, "/v1")


def test_fifteen_senders_keep_isolated_native_contexts():
    asyncio.run(exercise())


async def exercise():
    import json

    seen = set()
    admitted = []
    sessions = []

    async def fixture(request):
        body = json.loads(request.content)
        assert body["model"] == "gpt-5.2" and body["reasoning"]["effort"] == "none"
        users = [item for item in body["input"] if item.get("role") == "user"]
        message, = users
        text = message["content"][0]["text"] if isinstance(message["content"], list) else message["content"]
        assert text not in seen
        seen.add(text)
        return httpx.Response(200, headers={"Content-Type": "text/event-stream"},
                              text=response_events(len(seen), None, {}, text))

    async def bill():
        raise AssertionError("The isolation control does not call billing")

    key = "synthetic-isolation-capability"
    async with httpx.AsyncClient(transport=httpx.MockTransport(fixture)) as http:
        async with AsyncOpenAI(api_key=key, base_url="http://127.0.0.1:12345/v1",
                               max_retries=0, http_client=http) as model:
            app = create_pipecat_app(
                client=model, capability=key, config=load_config(), knowledge=None,
                mcp_tools=[StructuredTool.from_function(
                    name="get_current_bill", description="Read the current bill.", coroutine=bill,
                )],
                ledger=UsageLedger(), sessions=sessions, admit=admitted.append, single_conversation=False,
            )
            async with app.router.lifespan_context(app):
                async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                             base_url="http://fixture") as evaluator:
                    path = "/webhooks/rest/webhook"

                    async def turn(index):
                        sender = f"fixture-{index}"
                        await evaluator.post(path, json={"sender": sender, "message": "/session_start"})
                        answer = await evaluator.post(path, json={"sender": sender, "message": sender})
                        assert answer.json() == [{"recipient_id": sender, "text": sender}]
                        response = await evaluator.get(f"/conversations/{sender}/engine_tokens")
                        assert response.json()["generations"] == 1
                        assert response.json()["cached"] == 3

                    await asyncio.gather(*(turn(i) for i in range(15)))
    assert len(sessions) == len(admitted) == len(seen) == 15
    assert all(lane.engine.closed and lane.engine.runner_task.done() for lane in sessions)
