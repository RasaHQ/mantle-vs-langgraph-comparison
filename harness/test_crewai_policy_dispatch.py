import unittest

from crewai_policy_dispatch import PolicyDispatcher


class FakeRPC:
    def __init__(self, sender):
        self.sender = sender
        self.policy = self
        self.closed = False

    async def dispatch(self, operation):
        return {"result": [self.sender, operation]}

    async def aclose(self):
        self.closed = True


class PolicyDispatchTests(unittest.IsolatedAsyncioTestCase):
    async def test_separate_sessions_and_shutdown(self):
        owner = PolicyDispatcher(FakeRPC, lambda sender: {"sender": sender}, max_conversations=2)
        for sender in ("one", "two"):
            response = await owner.dispatch({"sender": sender, "operation": ["start", []]})
            self.assertEqual(response["usage"]["sender"], sender)
        with self.assertRaises(ValueError):
            await owner.dispatch({"sender": "three", "operation": ["start", []]})
        sessions = list(owner.sessions.values())
        await owner.close()
        self.assertTrue(all(session.closed for session in sessions))
        with self.assertRaises(ValueError):
            await owner.dispatch({"sender": "one", "operation": ["start", []]})

    async def test_rejects_bad_start_and_sender(self):
        owner = PolicyDispatcher(FakeRPC, lambda _: {}, max_conversations=1)
        for request in ({"sender": "one", "operation": ["say", ["hello"]]},
                        {"sender": "../bad", "operation": ["start", []]}):
            with self.assertRaises(ValueError):
                await owner.dispatch(request)
        self.assertEqual(owner.sessions, {})

    async def test_agent_usage_reaches_policy_accounting(self):
        captured = []
        owner = PolicyDispatcher(FakeRPC, lambda _: {'status': 'complete'}, max_conversations=1,
                                 record_agent=lambda sender, rows: captured.append((sender, rows)))
        row = {'usage': {'prompt_tokens': 2, 'completion_tokens': 1}}
        await owner.dispatch({'sender': 'one', 'operation': ['start', []], 'agent_usage': [row]})
        self.assertEqual(captured, [('one', [row])])
        await owner.close()
