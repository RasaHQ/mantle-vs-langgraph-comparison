import asyncio
from contextlib import contextmanager
from pathlib import Path
import unittest

from adapter_services import run_admitted_cohort

ROOT = Path(__file__).resolve().parents[1]


class Admission:
    def __init__(self, events, allowed=True): self.events, self.allowed = events, allowed
    def reserve(self): self.events.append('reserve'); return self.allowed
    def admit_request(self, *_): return True
    def finish(self, success): self.events.append(('finish', success))


class ServiceTests(unittest.TestCase):
    def call(self, admission, credential, **extra):
        return run_admitted_cohort('langchain', admission=admission, credential_loader=credential,
            rasa_python='python', log_path=ROOT / 'unused', worker_argv=['worker'], worker_env={},
            root=ROOT, project=ROOT, timestamp='test', runs=1, scratch=ROOT,
            tokenizer_cache=ROOT, max_conversations=1, record_shutdown=lambda _: None,
            evaluate=lambda *_: None, **extra)

    def test_refusal_precedes_credentials(self):
        events = []
        def credential(): raise AssertionError('credential accessed')
        with self.assertRaises(PermissionError):
            asyncio.run(self.call(Admission(events, False), credential))
        self.assertEqual(events, ['reserve'])

    def test_reservation_services_worker_and_settlement_order(self):
        events = []
        @contextmanager
        def gateway(_cap, _key, *, role, admit):
            events.append(('start', role))
            try: yield {'agent': 21001, 'retrieval': 21002}[role]
            finally: events.append(('stop', role))
        @contextmanager
        def mcp(_python, _cap, *, log_path):
            events.append(('start', 'mcp'))
            try: yield 21003
            finally: events.append(('stop', 'mcp'))
        async def runner(_framework, **kwargs):
            self.assertEqual(set(kwargs['routes']), {'agent', 'retrieval', 'mcp'})
            self.assertNotIn('OPENAI_API_KEY', kwargs['worker_env'])
            events.append('evaluate')
        def credential(): events.append('credential'); return 'fixture'
        asyncio.run(self.call(Admission(events), credential, gateway=gateway, mcp=mcp, runner=runner))
        self.assertEqual(events, ['reserve', 'credential', ('start', 'agent'),
            ('start', 'retrieval'), ('start', 'mcp'), 'evaluate', ('stop', 'mcp'),
            ('stop', 'retrieval'), ('stop', 'agent'), ('finish', True)])

    def test_failure_is_settled_as_unsuccessful(self):
        events = []
        def credential(): raise RuntimeError('credential unavailable')
        with self.assertRaisesRegex(RuntimeError, 'credential unavailable'):
            asyncio.run(self.call(Admission(events), credential))
        self.assertEqual(events, ['reserve', ('finish', False)])
