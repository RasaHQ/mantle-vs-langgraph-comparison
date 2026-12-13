"""Keep a provider-confirmed silent completion from crashing an evaluator turn."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from .worker import CrewAIReference


class CrewAIEmptyReplyTest(unittest.IsolatedAsyncioTestCase):
    async def test_only_confirmed_empty_native_completion_preserves_policy_replies(self):
        class Policy:
            stopped = False
            replies = ["The task is complete."]

            async def begin(self, text):
                return None

            async def binding(self):
                return SimpleNamespace(prompt="Policy", context="Context", tool_schemas=[])

        async def confirmed_stop(agent, messages, scope, draining):
            scope.empty_reply = True
            raise ValueError("Invalid response from LLM call - None or empty.")

        async def unconfirmed_stop(agent, messages, scope, draining):
            raise ValueError("Invalid response from LLM call - None or empty.")

        worker = CrewAIReference(None, lambda *_: Policy(), "fixture", None)
        with patch("agents.crewai.worker.native_agent"), patch("agents.crewai.worker.kickoff", confirmed_stop):
            self.assertEqual(await worker.turn("Thanks"), ["The task is complete."])

        with patch("agents.crewai.worker.native_agent"), patch("agents.crewai.worker.kickoff", unconfirmed_stop):
            with self.assertRaisesRegex(ValueError, "None or empty"):
                await worker.turn("Thanks")
