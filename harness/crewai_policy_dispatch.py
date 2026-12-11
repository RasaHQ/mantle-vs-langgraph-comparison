"""Route policy operations to independent CrewAI conversation state."""

import re


class PolicyDispatcher:
    """Create one reference-policy RPC per sender and close every session."""

    def __init__(self, rpc_factory, usage, *, max_conversations, record_agent=None):
        if not callable(rpc_factory) or not callable(usage):
            raise ValueError("Expected policy and usage callbacks")
        if type(max_conversations) is not int or not 1 <= max_conversations <= 93:
            raise ValueError("Expected one to 93 conversations")
        self.rpc_factory = rpc_factory
        self.usage = usage
        self.record_agent = record_agent
        self.max_conversations = max_conversations
        self.sessions = {}
        self.closed = False

    async def dispatch(self, request):
        if (self.closed or not isinstance(request, dict)
                or set(request) not in ({"sender", "operation"}, {"sender", "operation", "agent_usage"})):
            raise ValueError("Expected a sender and policy operation")
        sender = request["sender"]
        if not isinstance(sender, str) or not re.fullmatch(r"[\w.:@-]{1,128}", sender):
            raise ValueError("Invalid sender")
        operation = request["operation"]
        agent_usage = request.get("agent_usage", [])
        if not isinstance(agent_usage, list) or (agent_usage and self.record_agent is None):
            raise ValueError("Invalid agent usage records")
        if (not isinstance(operation, list) or len(operation) != 2
                or not isinstance(operation[0], str) or not isinstance(operation[1], list)):
            raise ValueError("Invalid policy operation")
        if sender not in self.sessions:
            if len(self.sessions) >= self.max_conversations:
                raise ValueError("Conversation limit exhausted")
            if operation != ["start", []]:
                raise ValueError("A new conversation must start first")
            self.sessions[sender] = self.rpc_factory(sender)
        if agent_usage:
            self.record_agent(sender, agent_usage)
        result = await self.sessions[sender].dispatch(operation)
        if not isinstance(result, dict):
            raise TypeError("Policy RPC must return an object")
        return {**result, "usage": self.usage(sender)}

    async def close(self):
        if self.closed:
            return
        self.closed = True
        errors = []
        for rpc in self.sessions.values():
            close = getattr(rpc.policy, "aclose", None)
            if close is not None:
                try:
                    await close()
                except Exception as error:
                    errors.append(error)
        if errors:
            raise RuntimeError("A policy session failed to close") from errors[0]
