"""Exercise the native worker with scripted loopback services, without providers."""
import asyncio
from contextlib import contextmanager
import http.client
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

from adapter_live import execute, seed_tokenizer
from fixture_gateway import fixture_gateway

ROOT = Path(__file__).resolve().parents[1]


class LangChainNativeLifecycleTest(unittest.TestCase):
    def test_worker_conversation_and_shutdown(self):
        steps = [('transfer_to_bill_inquiry', {}), ('get_current_bill', {}),
                 ('finish_task', {}, 'Your June bill is $142.50, due July 15.'),
                 (None, {}, '')]
        requests = []

        @contextmanager
        def gateway(capability, _key, *, role, admit, log_path=None):
            def respond(path, body):
                requests.append((role, path))
                if role == 'retrieval' and path == '/v1/embeddings':
                    inputs = body['input']
                    return {'object': 'list', 'model': body['model'],
                            'data': [{'object': 'embedding', 'index': i, 'embedding': [1.0, 0.0]}
                                     for i in range(len(inputs))],
                            'usage': {'prompt_tokens': 0, 'total_tokens': 0}}
                if role != 'agent' or path != '/v1/chat/completions' or not steps:
                    raise ValueError('Unexpected scripted request')
                name, arguments, *spoken = steps.pop(0)
                message = {'role': 'assistant', 'content': spoken[0] if spoken else ''}
                if name:
                    if name not in {item['function']['name'] for item in body['tools']}:
                        raise ValueError('Expected tool was not offered')
                    message['tool_calls'] = [{'id': 'fixture-' + str(len(steps)), 'type': 'function',
                        'function': {'name': name, 'arguments': json.dumps(arguments)}}]
                return {'id': 'fixture', 'object': 'chat.completion', 'created': 0, 'model': 'gpt-5.2',
                        'usage': {'prompt_tokens': 20, 'completion_tokens': 8, 'total_tokens': 28},
                        'choices': [{'index': 0, 'message': message,
                                     'finish_reason': 'tool_calls' if name else 'stop'}]}
            with fixture_gateway(capability, respond) as port:
                yield port

        async def evaluator(_framework, _project, url, _timestamp, _runs):
            conn = http.client.HTTPConnection('127.0.0.1', int(url.rsplit(':', 1)[1]), timeout=30)
            try:
                for message in ('/session_start', 'How much is my current phone bill, and when is it due?'):
                    conn.request('POST', '/webhooks/rest/webhook',
                                 json.dumps({'sender': 'fixture', 'message': message}),
                                 {'Content-Type': 'application/json'})
                    response = conn.getresponse()
                    data = response.read()
                    self.assertEqual(response.status, 200, data)
                self.assertEqual(json.loads(data)[-1]['text'], 'Your June bill is $142.50, due July 15.')
                conn.request('GET', '/conversations/fixture/tracker')
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                events = json.loads(response.read())['events']
                self.assertTrue(any(event.get('event') == 'tool_executed' for event in events))
            finally:
                conn.close()

        with TemporaryDirectory(prefix='langchain-native-', dir=ROOT) as tmp:
            root = Path(tmp).resolve()
            project, scratch, tokenizer, logs = [root / name for name in ('project', 'scratch', 'tokenizer', 'logs')]
            for path in (project, scratch, tokenizer, logs):
                path.mkdir()
            worker = ROOT / '.venv-langchain' / 'bin' / 'python'
            seed_tokenizer(tokenizer, [worker, Path(sys.executable)])
            records = asyncio.run(execute('langchain', project=project, scratch=scratch, tokenizer=tokenizer,
                log_dir=logs, timestamp='fixture', runs=1, max_conversations=1, api_key='scripted-only',
                evaluate=evaluator, gateway=gateway, worker_python=worker))
            self.assertEqual(records, [{'state': 'stopped', 'conversations': 1, 'shutdown': True}])
            self.assertFalse(steps)
            self.assertTrue(any(role == 'retrieval' for role, _ in requests))
            self.assertTrue(any(role == 'agent' for role, _ in requests))


if __name__ == '__main__':
    unittest.main()
