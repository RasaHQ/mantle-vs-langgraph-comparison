"""Serve the stock evaluator with one admitted CrewAI worker per sender."""

from contextlib import AsyncExitStack
from dataclasses import dataclass

from .model import crewai_model
from .transport import create_app
from .worker import CrewAIReference


@dataclass(frozen=True)
class SenderBinding:
    """Resources supplied for a sender by the release and budget owner."""

    agent_origin: str
    agent_capability: str
    policy_factory: object
    observe_request: object


class SenderWorker:
    observes_replies = True

    def __init__(self, sender, observe, open_admitted_sender):
        self.sender = sender
        self.observe = observe
        self.open_admitted_sender = open_admitted_sender
        self.resources = AsyncExitStack()
        self.worker = None

    async def open(self):
        if self.worker is None:
            async with AsyncExitStack() as setup:
                binding = await setup.enter_async_context(self.open_admitted_sender(self.sender))
                model = await setup.enter_async_context(crewai_model(
                    binding.agent_origin, binding.agent_capability, binding.observe_request,
                ))
                worker = CrewAIReference(model, binding.policy_factory, self.sender, self.observe)
                setup.push_async_callback(worker.aclose)
                self.resources = setup.pop_all()
                self.worker = worker
        return self.worker

    async def start(self):
        return await (await self.open()).start()

    async def turn(self, text):
        return await (await self.open()).turn(text)

    async def preseed(self, events):
        if events:
            raise ValueError("The stock conversations have no initial tracker events")

    async def aclose(self):
        await self.resources.aclose()


def crewai_stock_app(open_admitted_sender, usage_payload):
    """Bind the stock evaluator routes to an owner-supplied sender admission.

    The admission context checks the release and atomically claims the sender's
    reservation before returning its gateway, policy and accounting bindings.
    Bind this ASGI application to an owned loopback listener.
    """
    def worker(sender, observe):
        return SenderWorker(sender, observe, open_admitted_sender)

    return create_app("crewai", worker, usage_payload)
