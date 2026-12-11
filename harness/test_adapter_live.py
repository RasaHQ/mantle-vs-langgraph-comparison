import asyncio
from contextlib import contextmanager
from pathlib import Path
import sys
import subprocess
from tempfile import TemporaryDirectory
import unittest

from adapter_live import execute

ROOT = Path(__file__).resolve().parents[1]

class LiveWiringTests(unittest.TestCase):
    def test_live_cli_refuses_before_loading_credentials(self):
        result = subprocess.run([sys.executable, str(ROOT / 'harness' / 'adapter_live.py'),
                                 'langchain', '--smoke'], cwd=ROOT,
                                env={'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'},
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('qualified durable unit admission', result.stderr)

    def test_adapter_command_refuses_no_key_smoke_and_full_run(self):
        env = {'PATH': '/usr/bin:/bin', 'PYTHONDONTWRITEBYTECODE': '1'}
        for framework in ('agno', 'crewai', 'deepagents', 'langchain', 'livekit', 'pipecat', 'strands'):
            for arguments in ([framework], [framework, '--smoke'], ['--smoke', framework]):
                with self.subTest(arguments=arguments):
                    result = subprocess.run([str(ROOT / 'run.sh'), *arguments], cwd=ROOT,
                                            env=env, capture_output=True, text=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('Missing RASA_BENCH_CREDENTIAL_FILE', result.stderr)
                    self.assertIn('qualified durable unit admission', result.stderr)

    def test_execute_refuses_without_admission_callback(self):
        with self.assertRaisesRegex(PermissionError, 'admission'):
            asyncio.run(execute('langchain', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=ROOT, timestamp='fixture', runs=1, max_conversations=1, api_key='synthetic',
                worker_python=sys.executable))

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
                gateway=gateway, mcp=mcp, runner=runner, worker_python=sys.executable,
                admit_request=lambda *_: True))
            self.assertIn('stopped', (Path(tmp) / 'worker-shutdown.json').read_text())
        self.assertEqual(result, [{'state': 'stopped'}])
        self.assertEqual(events, [('start', 'agent'), ('start', 'retrieval'), ('start', 'mcp'),
                                  'evaluate', ('stop', 'mcp'), ('stop', 'retrieval'), ('stop', 'agent')])

    def test_real_worker_socket_gateway_and_shutdown_with_scripted_responses(self):
        import socket
        from adapter_lifecycle import run_worker_evaluation
        from fixture_gateway import fixture_gateway
        program = r'''
import http.client,json,socket,sys
listener=socket.socket(fileno=int(sys.argv[-1])); binding=json.loads(sys.stdin.readline())
conn=http.client.HTTPConnection('127.0.0.1',binding['gateway_port'],timeout=3)
conn.request('POST','/v1/chat/completions','{}',{'Authorization':'Bearer '+binding['capability']})
assert conn.getresponse().status == 200
conn.close(); print(json.dumps({'state':'ready'}),flush=True)
client,_=listener.accept(); client.sendall(b'fixture'); client.close()
sys.stdin.read(); listener.close(); print(json.dumps({'state':'stopped','conversations':1}),flush=True)
'''
        @contextmanager
        def gateway(capability, _key, *, role, admit):
            with fixture_gateway(capability, lambda path, body: {'fixture': role}) as port:
                yield port
        @contextmanager
        def mcp(_python, _cap, *, log_path):
            # This test exercises the controller/worker path; MCP is tested separately.
            with socket.socket() as sock:
                sock.bind(('127.0.0.1', 0)); sock.listen()
                yield sock.getsockname()[1]
        async def evaluator(_framework, _project, url, _timestamp, _runs):
            port = int(url.rsplit(':', 1)[1])
            with socket.create_connection(('127.0.0.1', port), timeout=3) as client:
                self.assertEqual(client.recv(20), b'fixture')
        async def runner(framework, **kwargs):
            kwargs['worker_argv'] = [sys.executable, '-c', program]
            await run_worker_evaluation(framework, **kwargs)
        with TemporaryDirectory(dir=ROOT) as tmp:
            result = asyncio.run(execute('langchain', project=ROOT, scratch=ROOT, tokenizer=ROOT,
                log_dir=Path(tmp), timestamp='fixture', runs=1, max_conversations=1, api_key='synthetic',
                evaluate=evaluator, gateway=gateway, mcp=mcp, runner=runner, worker_python=sys.executable,
                admit_request=lambda *_: True))
            self.assertEqual(result, [{'state': 'stopped', 'conversations': 1}])
