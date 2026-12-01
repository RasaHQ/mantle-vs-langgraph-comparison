"""Verify independent admission, state and shutdown for stock concurrent senders."""

import asyncio
from contextlib import asynccontextmanager
import unittest
from unittest.mock import patch

from agents.langgraph_native.langgraph_native import events

from .service import SenderBinding, crewai_stock_app


class CrewAIServiceTest(unittest.IsolatedAsyncioTestCase):
    async def test_parallel_senders_keep_their_admission_state_and_usage(self):
        import httpx

        admitted, closed = [], []
        active = set()
        senders = [f"sender-{index}" for index in range(15)]
        all_admitted = asyncio.Event()

        @asynccontextmanager
        async def admit(sender):
            if sender not in senders:
                raise PermissionError("Sender has no atomic reservation")
            admitted.append(sender)
            active.add(sender)
            if len(active) == len(senders):
                all_admitted.set()
            try:
                await asyncio.wait_for(all_admitted.wait(), 4)
                yield SenderBinding("fixture-origin", sender, None, None)
            finally:
                active.remove(sender)
                closed.append(sender)

        @asynccontextmanager
        async def model(origin, capability, observe_request):
            self.assertIn(capability, active)
            yield capability
            self.assertIn(capability, active)

        class Worker:
            def __init__(self, model, factory, sender, observe):
                self.sender = sender
                self.observe = observe
                if model != sender:
                    raise ValueError("A different sender's admission was reused")
                self.history = []

            async def start(self):
                self.observe(events.bot(self.sender))
                return [self.sender]

            async def turn(self, text):
                self.history.append(text)
                reply = " ".join(self.history)
                self.observe(events.bot(reply))
                return [reply]

            async def aclose(self):
                if self.sender not in active:
                    raise ValueError("The policy closed after the reservation")

        def usage(sender):
            return {"session_id": sender}

        with patch("agents.crewai.service.crewai_model", model), patch("agents.crewai.service.CrewAIReference", Worker):
            app = crewai_stock_app(admit, usage)
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
                async with httpx.AsyncClient(transport=transport, base_url="http://fixture") as client:
                    async def reply(sender, text):
                        return await client.post("/webhooks/rest/webhook", json={"sender": sender, "message": text})

                    started = await asyncio.gather(*(reply(sender, "/session_start") for sender in senders))
                    for sender, response in zip(senders, started, strict=True):
                        self.assertEqual(response.json(), [{"recipient_id": sender, "text": sender}])
                    await asyncio.gather(*(reply(sender, sender) for sender in senders))
                    for sender in senders:
                        response = await reply(sender, "followup")
                        self.assertEqual(response.json()[0]["text"], f"{sender} followup")
                        tracker = await client.get(f"/conversations/{sender}/tracker")
                        users = [event["text"] for event in tracker.json()["events"] if event["event"] == "user"]
                        self.assertEqual(users, [sender, "followup"])
                        usage_response = await client.get(f"/conversations/{sender}/engine_tokens")
                        self.assertEqual(usage_response.json()["session_id"], sender)
                    denied = await reply("unadmitted", "hello")
                    self.assertEqual(denied.status_code, 500)
                    self.assertEqual(sorted(admitted), sorted(senders))

        self.assertEqual(sorted(closed), sorted(senders))
        self.assertFalse(active)
