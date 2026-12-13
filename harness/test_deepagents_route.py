"""Provider-free check of the Deep Agents binding at the shared lifecycle seam."""
import asyncio
from contextlib import contextmanager
from pathlib import Path
import unittest
from unittest.mock import patch

from adapter_lifecycle import run_worker_evaluation
from adapter_live import execute
from agents.deepagents.server import validate_binding

ROOT = Path(__file__).resolve().parents[1]


class DeepAgentsRouteTests(unittest.TestCase):
    def test_execution_composes_deepagents_services_offline(self):
        events = []

        @contextmanager
        def gateway(_capability, key, *, role, admit, log_path=None):
            self.assertEqual(key, 'synthetic')
            events.append('start-' + role)
            try:
                yield {'agent': 21001, 'retrieval': 21002}[role]
            finally:
                events.append('stop-' + role)

        @contextmanager
        def mcp(_python, _capability, *, log_path):
            events.append('start-mcp')
            try:
                yield 21003
            finally:
                events.append('stop-mcp')

        async def runner(framework, **kwargs):
            self.assertEqual(framework, 'deepagents')
            self.assertEqual(kwargs['worker_argv'][-1], 'agents.deepagents.server')
            self.assertNotIn('OPENAI_API_KEY', kwargs['worker_env'])
            self.assertEqual({role: route[0] for role, route in kwargs['routes'].items()},
                             {'agent': 21001, 'retrieval': 21002, 'mcp': 21003})
            events.append('evaluated')
            kwargs['record_shutdown']({'state': 'stopped'})

        with patch.object(Path, 'write_text'), patch('adapter_live.os.replace'):
            records = asyncio.run(execute('deepagents', project=ROOT, scratch=ROOT,
                tokenizer=ROOT, log_dir=ROOT, timestamp='fixture', runs=1,
                max_conversations=1, api_key='synthetic', gateway=gateway, mcp=mcp,
                runner=runner, worker_python=__import__('sys').executable))
        self.assertEqual(records, [{'state': 'stopped'}])
        self.assertEqual(events, ['start-agent', 'start-retrieval', 'start-mcp', 'evaluated',
                                  'stop-mcp', 'stop-retrieval', 'stop-agent'])

    def test_one_conversation_binding_and_shutdown(self):
        events = []

        @contextmanager
        def worker(argv, binding, **kwargs):
            self.assertEqual(argv, ['python', '-m', 'agents.deepagents.server'])
            self.assertEqual(binding['max_conversations'], 1)
            self.assertEqual(validate_binding(binding, 21004), {
                ('127.0.0.1', 21001), ('127.0.0.1', 21002), ('127.0.0.1', 21003)})
            events.append('ready')
            try:
                yield 21004, {'state': 'ready'}
            finally:
                events.append('stopped')
                kwargs['on_stopped']({'state': 'stopped'})

        async def evaluate(framework, project, url, timestamp, runs):
            self.assertEqual((framework, url, runs), ('deepagents', 'http://127.0.0.1:21004', 1))
            events.append('evaluated')

        asyncio.run(run_worker_evaluation(
            'deepagents', worker_argv=['python', '-m', 'agents.deepagents.server'], worker_env={},
            root=ROOT, project=ROOT, timestamp='fixture', runs=1,
            routes={'agent': (21001, 'a' * 32), 'retrieval': (21002, 'b' * 32),
                    'mcp': (21003, 'c' * 32)}, scratch=ROOT, tokenizer_cache=ROOT,
            max_conversations=1, record_shutdown=lambda record: events.append(record['state'] + '-recorded'),
            evaluate=evaluate, worker=worker))
        self.assertEqual(events, ['ready', 'evaluated', 'stopped', 'stopped-recorded'])


if __name__ == '__main__':
    unittest.main()
