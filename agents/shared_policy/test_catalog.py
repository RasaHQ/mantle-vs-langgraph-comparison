import unittest
from unittest.mock import patch

from langgraph_native import specialists

from .catalog import specialist_policies
from .policy import _tool_schema


class CatalogParityTest(unittest.TestCase):
    def test_native_catalog_matches_reference_specialists(self):
        def describe(skill, body, tools, gates=None, mcp_names=frozenset()):
            return skill, body, [_tool_schema(tool) for tool in tools], gates or {}, mcp_names

        def observe(_model, _config, skill, body, tools, gates=None, mcp_tools=frozenset()):
            return describe(skill, body, tools, gates, mcp_tools)

        with patch.object(specialists, "_agent", observe):
            reference = specialists.build_specialists(None, None, [])
        native = {node: describe(*binding) for node, binding in specialist_policies([]).items()}
        self.assertEqual(native, reference)
