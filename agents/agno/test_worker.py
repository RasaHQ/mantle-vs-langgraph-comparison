import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from .worker import require_evaluator_sender, validate_binding


class WorkerBindingTest(unittest.TestCase):
    def test_distinct_role_routes_and_bounded_cohort(self):
        with TemporaryDirectory() as temp:
            root = str(Path(temp).resolve())
            binding = {
                "agent": {"port": 6101, "capability": "fixture-for-agent-requests"},
                "retrieval": {"port": 6102, "capability": "fixture-for-retrieval-requests"},
                "mcp_port": 6103, "max_conversations": 93,
                "scratch": root, "tokenizer_cache": root,
            }
            self.assertEqual(validate_binding(binding, 6104), {
                ("127.0.0.1", port) for port in (6101, 6102, 6103)
            })
            binding["max_conversations"] = 94
            with self.assertRaisesRegex(ValueError, "admitted comparison conversation count"):
                validate_binding(binding, 6104)
            binding["max_conversations"] = 93
            with self.assertRaisesRegex(ValueError, "distinct numeric loopback ports"):
                validate_binding(binding, 6101)


class WorkerConcurrencyTest(unittest.IsolatedAsyncioTestCase):
    async def test_fifteen_evaluator_sessions_are_isolated_and_shutdown(self):
        import httpx
        from langchain_core.tools import StructuredTool
        from openai import AsyncOpenAI

        from langgraph_native.config import load_config
        from langgraph_native.usage import UsageLedger

        from .agno_lane import create_agno_app

        def unexpected_wire(_request):
            self.fail("A greeting tried to send a provider request")

        def current_bill():
            return {}

        billing = StructuredTool.from_function(
            current_bill, name="get_current_bill", description="Fetch the current bill.",
        )
        sessions = []
        async with httpx.AsyncClient(transport=httpx.MockTransport(unexpected_wire)) as wire:
            client = AsyncOpenAI(
                base_url="http://127.0.0.1:6101/v1", api_key="fixture-only",
                max_retries=0, http_client=wire,
            )
            app = create_agno_app(
                client=client, config=load_config(), knowledge=None, mcp_tools=[billing],
                ledger=UsageLedger(), sessions=sessions, admit=require_evaluator_sender,
                max_conversations=15,
            )
            senders = [f"sim-{uuid4()}" for _ in range(15)]
            async with app.router.lifespan_context(app), httpx.AsyncClient(
                base_url="http://fixture", transport=httpx.ASGITransport(app=app),
            ) as rest:
                async def greet(sender):
                    return await rest.post("/webhooks/rest/webhook", json={
                        "sender": sender, "message": "/session_start",
                    })

                self.assertEqual((await greet("different-engine")).status_code, 403)
                replies = await asyncio.gather(*(greet(sender) for sender in senders))
                self.assertEqual([row.raise_for_status().json()[0]["recipient_id"] for row in replies], senders)
                self.assertEqual((await greet(f"sim-{uuid4()}")).status_code, 409)
                self.assertEqual(len({id(session.policy.state) for session in sessions}), 15)
            self.assertTrue(all(session.closed for session in sessions))
