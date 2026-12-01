"""Exercise the native turn boundary through the real policy and tool path."""

from unittest import IsolatedAsyncioTestCase

from langchain_core.messages import AIMessage
from langchain_core.tools import StructuredTool

from .langchain_lane import FullSuiteLangChain


class ScriptedModel:
    def __init__(self, tool_calls):
        self.tool_calls = tool_calls
        self.calls = 0

    def bind_tools(self, tools, **kwargs):
        return self

    async def ainvoke(self, messages):
        self.calls += 1
        if self.calls > self.tool_calls:
            return AIMessage(content="Done.")
        return AIMessage(content="", tool_calls=[{
            "id": f"call-{self.calls}", "name": "search_knowledge", "args": {"query": "Policy"},
        }])


class Knowledge:
    async def search(self, query, sender):
        return "Fixture policy."


def agent(model):
    async def unused_bill():
        raise AssertionError("Billing is outside the turn-bound fixture")

    mock_bill = StructuredTool.from_function(
        coroutine=unused_bill, name="get_current_bill", description="Fixture bill tool",
    )
    return FullSuiteLangChain("fixture", model, Knowledge(), [mock_bill],
                              lambda event: None, lambda reply, node: None)


class TurnBoundTest(IsolatedAsyncioTestCase):
    async def test_allows_a_reply_on_the_eightieth_model_step(self):
        model = ScriptedModel(tool_calls=79)
        worker = agent(model)
        self.assertEqual(await worker.turn("I have a policy question."), ["Done."])
        self.assertEqual(model.calls, 80)

    async def test_a_turn_cannot_use_an_eighty_first_model_step(self):
        model = ScriptedModel(tool_calls=80)
        worker = agent(model)
        with self.assertRaisesRegex(RuntimeError, "per-turn model bound"):
            await worker.turn("I have a policy question.")
        self.assertEqual(model.calls, 80)
