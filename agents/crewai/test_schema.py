"""Keep the stock MCP add-on identifiers valid in CrewAI's strict wire schema."""

import asyncio
from copy import deepcopy
import unittest

from .worker import arguments_model


class CrewAISchemaTest(unittest.TestCase):
    def test_plan_tools_have_typed_array_items_in_the_native_payload(self):
        from crewai.llms.providers.openai.completion import OpenAICompletion
        from crewai.tools.base_tool import Tool

        original = {
            "type": "object",
            "properties": {
                "addon_ids": {
                    "anyOf": [{"items": {}, "type": "array"}, {"type": "null"}],
                    "default": None,
                },
            },
        }
        unchanged = deepcopy(original)
        model = OpenAICompletion(model="gpt-5.2", api_key="fixture-only",
                                 base_url="http://127.0.0.1:1/v1")
        try:
            for name in ("calculate_plan_cost", "apply_plan_change"):
                tool = Tool(name=name, description="Fixture", func=lambda **_: None,
                            args_schema=arguments_model(name, original))
                native, = model._convert_tools_for_interference([{"type": "function", "function": {
                    "name": name, "description": tool.description, "parameters": tool.args_schema.model_json_schema(),
                }}])
                field = native["function"]["parameters"]["properties"]["addon_ids"]
                array, = [choice for choice in field["anyOf"] if choice["type"] == "array"]
                self.assertEqual(array["items"], {"type": "string"})
        finally:
            model._get_sync_client().close()
            asyncio.run(model._get_async_client().close())
        self.assertEqual(original, unchanged)
