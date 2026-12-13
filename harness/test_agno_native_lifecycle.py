"""Exercise the real Agno worker with only scripted loopback services."""
import asyncio
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

import httpx

from agents.agno.qualify import ResponsesFixture, SAMPLES
from adapter_live import execute, seed_tokenizer
from fixture_gateway import fixture_gateway

ROOT = Path(__file__).resolve().parents[1]


class AgnoNativeLifecycleTest(unittest.TestCase):
    def test_worker_starts_serves_and_shuts_down(self):
        requests = []
        scripted = ResponsesFixture()
        user_text, sequence = SAMPLES["bill_inquiry_happy_path"][0]
        scripted.load(sequence)

        @contextmanager
        def gateway(capability, api_key, *, role, admit, log_path=None):
            self.assertEqual(api_key, 'scripted-only')
            def respond(path, body):
                requests.append((role, path))
                if role == 'agent' and path == '/v1/responses':
                    request = httpx.Request('POST', 'http://127.0.0.1:19001/v1/responses', json=body)
                    return scripted.response(request).json()
                if role != 'retrieval' or path != '/v1/embeddings':
                    raise ValueError('Unexpected scripted request')
                inputs = body['input']
                return {'object': 'list', 'model': body['model'],
                        'data': [{'object': 'embedding', 'index': i, 'embedding': [1.0, 0.0]}
                                 for i in range(len(inputs))],
                        'usage': {'prompt_tokens': 0, 'total_tokens': 0}}
            with fixture_gateway(capability, respond) as port:
                yield port

        async def evaluator(_framework, _project, url, _timestamp, _runs):
            port = int(url.rsplit(':', 1)[1])
            conn = http.client.HTTPConnection('127.0.0.1', port, timeout=5)
            try:
                conn.request('GET', '/status')
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())['engine_version'], 'agno')
                sender = 'sim-' + str(uuid4())
                conn.request('POST', '/webhooks/rest/webhook',
                             json.dumps({'sender': sender, 'message': '/session_start'}),
                             {'Content-Type': 'application/json'})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())[0]['recipient_id'], sender)
                conn.request('POST', '/webhooks/rest/webhook',
                             json.dumps({'sender': sender, 'message': user_text}),
                             {'Content-Type': 'application/json'})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                replies = json.loads(response.read())
                self.assertEqual(replies[-1]['text'], sequence[-1])
                self.assertFalse(scripted.steps)
                self.assertIn('get_current_bill', scripted.results)
            finally:
                conn.close()

        with TemporaryDirectory(prefix='agno-native-test-', dir=ROOT) as tmp:
            root = Path(tmp).resolve()
            project, scratch, tokenizer, logs = [root / name for name in ('project', 'scratch', 'tokenizer', 'logs')]
            for path in (project, scratch, tokenizer, logs):
                path.mkdir()
            worker = ROOT / '.venv-agno' / 'bin' / 'python'
            seed_tokenizer(tokenizer, [worker, Path(sys.executable)])
            records = asyncio.run(execute('agno', project=project, scratch=scratch,
                tokenizer=tokenizer, log_dir=logs, timestamp='scripted', runs=1,
                max_conversations=1, api_key='scripted-only', evaluate=evaluator,
                gateway=gateway, worker_python=worker))
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0]['state'], 'stopped')
            self.assertTrue(records[0]['shutdown'])
            self.assertEqual(records[0]['conversations'], 1)
            self.assertTrue(any(role == 'retrieval' for role, _ in requests))
            self.assertTrue(any(role == 'agent' for role, _ in requests))


if __name__ == '__main__':
    unittest.main()
