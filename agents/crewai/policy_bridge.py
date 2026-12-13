"""Exchange shared reference policy operations across separate SDK environments."""

from dataclasses import asdict
from inspect import isawaitable
from types import SimpleNamespace

OPERATIONS = {
    "start": 0, "begin": 1, "binding": 0, "call_tool": 3, "advance": 0, "say": 1,
}


class ReferencePolicyRPC:
    """Run a single conversation's shared policy and return its observed events."""

    def __init__(self, policy_factory, sender):
        self.events = []
        self.notes = []
        self.policy = policy_factory(sender, self.events.append, self.notes.append)

    async def dispatch(self, request):
        operation, arguments = request
        if operation not in OPERATIONS or len(arguments) != OPERATIONS[operation]:
            raise ValueError("Invalid shared policy operation")
        result = getattr(self.policy, operation)(*arguments)
        if isawaitable(result):
            result = await result
        if operation == "binding":
            result = asdict(result)
        response = {
            "result": result, "stopped": self.policy.stopped,
            "replies": list(self.policy.replies), "events": list(self.events), "notes": list(self.notes),
        }
        self.events.clear()
        self.notes.clear()
        return response


class RemoteReferencePolicy:
    """Use an owned ordered exchange and forward only actual policy observations."""

    def __init__(self, exchange, close, observe, note):
        self.exchange, self.close = exchange, close
        self.observe, self.note = observe, note
        self.replies, self.stopped = [], False

    async def operation(self, method, *args):
        data = await self.exchange((method, args))
        self.replies, self.stopped = data["replies"], data["stopped"]
        for event in data["events"]:
            self.observe(event)
        for note in data["notes"]:
            self.note(note)
        return data["result"]

    async def start(self):
        return await self.operation("start")

    async def begin(self, text):
        return await self.operation("begin", text)

    async def binding(self):
        return SimpleNamespace(**await self.operation("binding"))

    async def call_tool(self, name, arguments, call_id):
        return await self.operation("call_tool", name, arguments, call_id)

    async def advance(self):
        await self.operation("advance")

    async def say(self, text):
        await self.operation("say", text)

    async def aclose(self):
        await self.close()
