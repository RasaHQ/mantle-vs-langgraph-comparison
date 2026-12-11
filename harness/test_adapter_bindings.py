import json
from pathlib import Path
import unittest
from adapter_bindings import build_binding
from agents.langchain.worker import decode_binding
from agents.deepagents.server import validate_binding as validate_deepagents
from agents.agno.worker import validate_binding as validate_agno
from crewai_contract import validate_binding as validate_crewai

ROOT = str(Path(__file__).resolve().parents[1])
ARGS = dict(agent=(21001, 'a'*32), retrieval=(21002, 'b'*32), mcp=(21003, 'c'*32), scratch=ROOT, tokenizer_cache=ROOT)

class BindingTests(unittest.TestCase):
    def test_real_worker_validators(self):
        langchain = build_binding('langchain', **ARGS)
        self.assertEqual(decode_binding(json.dumps(langchain)), langchain)
        validate_deepagents(build_binding('deepagents', **ARGS), 21004)
        validate_agno(build_binding('agno', **ARGS), 21004)
        validate_crewai(build_binding('crewai', **ARGS), 21004)

    def test_livekit_scope_is_explicit(self):
        self.assertEqual(build_binding('livekit', **ARGS, max_conversations=1)['max_conversations'], 1)
        self.assertNotIn('max_conversations', build_binding('langchain', **ARGS))
        self.assertNotIn('max_conversations', build_binding('strands', **ARGS))

    def test_duplicate_route_refused(self):
        with self.assertRaises(ValueError):
            build_binding('langchain', **(ARGS | {'mcp': ARGS['agent']}))

    def test_unimplemented_framework_refused(self):
        with self.assertRaises(ValueError):
            build_binding('unimplemented', **ARGS)
