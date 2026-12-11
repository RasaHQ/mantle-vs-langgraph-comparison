import asyncio
from contextlib import contextmanager
from pathlib import Path
import unittest
from unittest.mock import patch
from adapter_evaluator import evaluate_native

ROOT = Path(__file__).resolve().parents[1]

class EvaluatorTests(unittest.TestCase):
    def test_registration_scope_and_worker_url(self):
        events = []
        @contextmanager
        def register(name):
            events.append(('enter', name))
            try: yield
            finally: events.append(('exit', name))
        async def evaluate(setup, project, url, timestamp, runs):
            events.append(('evaluate', setup.engine, url, runs))
        with patch('pathlib.Path.is_file', return_value=True):
            asyncio.run(evaluate_native('langchain', ROOT, 'http://127.0.0.1:1234', 'test', 1,
                                        register=register, evaluate=evaluate))
        self.assertEqual([item[0] for item in events], ['enter', 'evaluate', 'exit'])
        self.assertEqual(events[1][1], 'langchain')

    def test_nonloopback_refused(self):
        with patch('pathlib.Path.is_file', return_value=True):
            with self.assertRaises(ValueError):
                asyncio.run(evaluate_native('langchain', ROOT, 'https://example.invalid', 'test', 1))
