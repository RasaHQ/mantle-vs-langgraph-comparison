import unittest
from pathlib import Path

from crewai_contract import validate_binding


class CrewAIContractTests(unittest.TestCase):
    def setUp(self):
        root = str(Path(__file__).resolve().parents[1])
        self.binding = {
            "agent": {"port": 21001, "capability": "a" * 32},
            "retrieval": {"port": 21002, "capability": "b" * 32},
            "mcp": {"port": 21003, "capability": "c" * 32},
            "max_conversations": 93,
            "scratch": root, "tokenizer_cache": root,
            "policy_python": "/usr/bin/python3",
        }

    def test_routes_and_scope(self):
        self.assertEqual(validate_binding(self.binding, 21004),
                         {("127.0.0.1", 21001), ("127.0.0.1", 21002), ("127.0.0.1", 21003)})

    def test_refuses_collisions_and_invalid_count(self):
        self.binding["mcp"]["port"] = 21001
        with self.assertRaises(ValueError):
            validate_binding(self.binding, 21004)
        self.binding["mcp"]["port"] = 21003
        self.binding["max_conversations"] = 94
        with self.assertRaises(ValueError):
            validate_binding(self.binding, 21004)

    def test_refuses_relative_interpreter_and_duplicate_capabilities(self):
        self.binding["policy_python"] = "python3"
        with self.assertRaises(ValueError):
            validate_binding(self.binding, 21004)
        self.binding["policy_python"] = "/usr/bin/python3"
        self.binding["retrieval"]["capability"] = self.binding["agent"]["capability"]
        with self.assertRaises(ValueError):
            validate_binding(self.binding, 21004)


if __name__ == "__main__":
    unittest.main()
