import asyncio
from contextlib import contextmanager
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from adapter_live import execute

ROOT = Path(__file__).resolve().parents[1]

class LiveWiringTests(unittest.TestCase):
    def test_services_route_worker_and_shutdown_without_keys(self):
        events = []
        @contextmanager
        def gateway(capability, api_key, *, role, admit):
            self.assertEqual(api_key, 'synthetic')
            self.assertTrue(admit(role, '/fixture', {}))
            events.append(('start', role))
            try: yield {'agent': 21001, 'retrieval': 21002}[role]
            finally: events.append(('stop', role))
        @contextmanager
        def mcp(_python, _capability, *, log_path):
            events.append(('start', 'mcp'))
            try: yield 21003
            finally: events.append(('stop', 'mcp'))
        async def runner(framework, **kwargs):
            self.assertEqual(framework, 'langchain')
            self.assertNotIn('OPENAI_API_KEY', kwargs['worker_env'])
            self.assertEqual({k: v[0] for k, v in kwargs['routes'].items()},
                             {'agent': 21001, 'retrieval': 21002, 'mcp': 21003})
            events.append('evaluate')
            kwargs['record_shutdown']({'state': 'stopped'})
        with TemporaryDirectory(dir=ROOT) as tmp:
            result = asyncio.run(execute('langchain', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=Path(tmp), timestamp='fixture', runs=1, max_conversations=1, api_key='synthetic',
                gateway=gateway, mcp=mcp, runner=runner, worker_python=sys.executable))
            self.assertIn('stopped', (Path(tmp) / 'worker-shutdown.json').read_text())
        self.assertEqual(result, [{'state': 'stopped'}])
        self.assertEqual(events, [('start', 'agent'), ('start', 'retrieval'), ('start', 'mcp'),
                                  'evaluate', ('stop', 'mcp'), ('stop', 'retrieval'), ('stop', 'agent')])
