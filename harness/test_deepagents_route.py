"""Provider-free check of the Deep Agents binding at the shared lifecycle seam."""
import asyncio
from contextlib import contextmanager
from pathlib import Path
import unittest

from adapter_lifecycle import run_worker_evaluation
from agents.deepagents.server import validate_binding

ROOT = Path(__file__).resolve().parents[1]


class DeepAgentsRouteTests(unittest.TestCase):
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
