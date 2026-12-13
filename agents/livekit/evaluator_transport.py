"""Reference text evaluator routes over an admitted native session factory."""

import asyncio
from contextlib import asynccontextmanager
import logging
import re
import time

from langgraph_native import events

CONVERSATION_ID = re.compile(r"[\w.:@-]{1,128}")

# The stock evaluator waits 30 s for the reply to one user turn and then sends it
# again. A turn still running after this deadline is cancelled: the worker stops
# waiting and starts no further model call, and the conversation and its resends
# fail at once instead of queueing. A provider call already sent may still finish
# at the provider and be billed; cancelling does not undo it.
TURN_DEADLINE_S = 25.0


class TurnDeadlineExceeded(TimeoutError):
    """A native turn ran past its reply deadline and was cancelled."""


class Conversation:
    """Keep ordered evaluator events while the native worker owns agent state."""

    def __init__(self, worker, sender):
        self.worker = worker
        self.sender = sender
        self.lock = asyncio.Lock()
        self.events = []
        self.started = False
        self.failed = False
        self.turn_deadline_s = TURN_DEADLINE_S

    async def turn(self, text, channel):
        async with self.lock:
            if self.failed:
                raise ValueError("The native session failed on an earlier turn")
            start = text.strip() == "/session_start"
            if start and self.started:
                return []
            if not self.started:
                self.events.append(events.session_started())
                self.started = True
            if not start:
                self.events.append(events.user(text, channel))
            operation = self.worker.start if start else self.worker.turn
            first_worker_event = len(self.events)
            try:
                try:
                    async with asyncio.timeout(self.turn_deadline_s) as deadline:
                        replies = await operation() if start else await operation(text)
                except TimeoutError as error:
                    if not deadline.expired():
                        raise
                    raise TurnDeadlineExceeded(
                        f"The native turn passed its {self.turn_deadline_s:g} s reply deadline "
                        "and was cancelled"
                    ) from error
                if not isinstance(replies, list) or any(
                    not isinstance(reply, str) or not reply.strip() for reply in replies
                ):
                    raise TypeError("Native worker returned invalid text replies")
                if getattr(self.worker, "observes_replies", False):
                    observed = [event["text"] for event in self.events[first_worker_event:]
                                if event["event"] == "bot"]
                    if observed != replies:
                        raise ValueError("Native reply tracker differs from the actual replies")
                else:
                    self.events.extend(events.bot(reply) for reply in replies)
            except BaseException as error:
                self.failed = True
                logging.getLogger(__name__).warning(
                    "Native turn failed for sender %s (%s)", self.sender, type(error).__name__,
                )
                raise
            return replies

    def observe(self, event):
        """Accept only events emitted by the native policy or tool wrapper."""
        kind = event.get("event")
        if kind == "bot" and getattr(self.worker, "observes_replies", False):
            self.events.append(event.copy())
            return
        if kind not in {
            "memory_set", "skill_activated", "skill_completed", "skill_interrupted",
            "skill_resumed", "skill_cancelled", "tool_executed",
        }:
            raise ValueError("Unexpected native observation")
        self.events.append(event.copy())

    async def preseed(self, incoming):
        async with self.lock:
            if self.started or self.failed:
                raise ValueError("Evaluator preseed must precede the first turn")
            await self.worker.preseed(incoming)
            self.events.extend({"timestamp": time.time(), **event} for event in incoming)

    def tracker(self, sender):
        latest = next((item for item in reversed(self.events) if item["event"] == "user"), {})
        return {
            "sender_id": sender, "slots": {}, "latest_message": latest.get("parse_data", {}),
            "latest_event_time": self.events[-1]["timestamp"] if self.events else None,
            "followup_action": None, "paused": False, "events": list(self.events),
            "latest_input_channel": latest.get("input_channel"), "active_loop": {},
            "latest_action_name": "action_listen",
        }


def create_app(profile, session_factory, usage_payload, *, single_conversation=False,
               turn_deadline_s=TURN_DEADLINE_S):
    """Expose the original Rasa text evaluator contract via a loopback server.

    Provide a native session factory with start, turn, preseed and aclose.
    The factory receives the sender id and a callback for genuine native
    policy and tool events. The owner binds the actual provider transport,
    read-only usage payload and admitted session identities.
    """
    from starlette.applications import Starlette
    from starlette.exceptions import HTTPException
    from starlette.responses import JSONResponse
    from starlette.routing import Route

    sessions = {}
    opening = asyncio.Lock()

    def identify(value):
        if not isinstance(value, str) or not CONVERSATION_ID.fullmatch(value):
            raise HTTPException(400, "invalid conversation id")
        return value

    async def session(sender):
        async with opening:
            if sender not in sessions:
                if single_conversation and sessions:
                    raise HTTPException(409, "this lane already owns a conversation")
                conversation = Conversation(None, sender)
                conversation.turn_deadline_s = turn_deadline_s
                conversation.worker = await session_factory(sender, conversation.observe)
                sessions[sender] = conversation
            return sessions[sender]

    @asynccontextmanager
    async def lifespan(app):
        try:
            yield
        finally:
            receipts = await asyncio.gather(
                *(conversation.worker.aclose() for conversation in sessions.values()),
                return_exceptions=True,
            )
            failures = [receipt for receipt in receipts if isinstance(receipt, BaseException)]
            if failures:
                raise RuntimeError("Native session shutdown failed") from failures[0]

    async def body(request):
        try:
            return await request.json()
        except ValueError as exc:
            raise HTTPException(400, "invalid JSON body") from exc

    async def webhook(request):
        payload = await body(request)
        if not isinstance(payload, dict):
            raise HTTPException(400, "expected a text turn")
        sender = identify(payload.get("sender"))
        text = payload.get("message")
        channel = payload.get("channel") or "rest"
        if not isinstance(text, str) or not text.strip() or not isinstance(channel, str):
            raise HTTPException(400, "invalid text turn")
        conversation = await session(sender)
        replies = await conversation.turn(text, channel)
        return JSONResponse([{"recipient_id": sender, "text": reply} for reply in replies])

    async def tracker(request):
        sender = identify(request.path_params["conversation_id"])
        if request.method == "POST":
            payload = await body(request)
            incoming = payload if isinstance(payload, list) else [payload]
            if not all(isinstance(event, dict) and isinstance(event.get("event"), str)
                       for event in incoming):
                raise HTTPException(400, "invalid tracker preseed")
            conversation = await session(sender)
            await conversation.preseed(incoming)
        conversation = sessions.get(sender)
        if conversation is None:
            conversation = Conversation(None, sender)
        return JSONResponse(conversation.tracker(sender))

    async def engine_tokens(request):
        sender = identify(request.path_params["conversation_id"])
        return JSONResponse(usage_payload(sender))

    async def status(request):
        return JSONResponse({"engine_version": profile, "model_file": profile,
                             "model_id": profile, "num_active_training_jobs": 0})

    async def version(request):
        return JSONResponse({"version": profile})

    return Starlette(routes=[
        Route("/status", status),
        Route("/version", version),
        Route("/webhooks/rest/webhook", webhook, methods=["POST"]),
        Route("/conversations/{conversation_id}/tracker", tracker),
        Route("/conversations/{conversation_id}/tracker/events", tracker, methods=["POST"]),
        Route("/conversations/{conversation_id}/engine_tokens", engine_tokens),
    ], lifespan=lifespan)
