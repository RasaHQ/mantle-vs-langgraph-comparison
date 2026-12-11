"""Exercise the CrewAI worker against local scripted model and MCP services."""
import argparse
from contextlib import ExitStack
import http.client
import json
import os
from pathlib import Path
import secrets
import sys

from adapter_bindings import build_binding
from adapter_mcp import mock_mcp
from adapter_process import worker_process
from fixture_gateway import fixture_gateway

ROOT = Path(__file__).resolve().parents[1]


def response(path, payload):
    if path == '/v1/embeddings':
        values = payload['input']
        if isinstance(values, str):
            values = [values]
        return {'object': 'list', 'model': payload['model'],
                'data': [{'object': 'embedding', 'index': i, 'embedding': [1.0, 0.0]}
                         for i in range(len(values))],
                'usage': {'prompt_tokens': len(values), 'total_tokens': len(values)}}
    if path == '/v1/chat/completions':
        return {'id': 'fixture', 'object': 'chat.completion', 'created': 1, 'model': 'gpt-5.2',
                'choices': [{'index': 0, 'finish_reason': 'stop',
                             'message': {'role': 'assistant', 'content': 'Hello from the fixture.'}}],
                'usage': {'prompt_tokens': 20, 'completion_tokens': 5, 'total_tokens': 25}}
    raise ValueError('Unexpected fixture route')


def request(port, path, payload):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
    try:
        connection.request('POST', path, json.dumps(payload), {'Content-Type': 'application/json'})
        reply = connection.getresponse()
        body = reply.read()
        if reply.status != 200:
            raise RuntimeError(f'Fixture worker returned HTTP {reply.status}')
        return json.loads(body)
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scratch', type=Path, required=True)
    args = parser.parse_args()
    scratch = args.scratch.resolve(strict=True)
    if not scratch.is_dir() or any(scratch.iterdir()):
        parser.error('Use an empty existing scratch directory')
    sdk = ROOT / '.venv-crewai/bin/python'
    policy = ROOT / '.venv-langgraph/bin/python'
    if not sdk.is_file() or not policy.is_file():
        parser.error('Run ./setup.sh --adapters first')
    tokens = {name: secrets.token_hex(24) for name in ('agent', 'retrieval', 'mcp')}
    env = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG') if key in os.environ}
    env.update(PYTHONPATH=f'{ROOT}:{ROOT / "agents/langgraph_native"}', PYTHONDONTWRITEBYTECODE='1',
               TMPDIR=str(scratch))
    records = []
    with ExitStack() as stack:
        worker_log = stack.enter_context((scratch / 'worker.log').open('x', encoding='utf-8'))
        ports = {role: stack.enter_context(fixture_gateway(tokens[role], response))
                 for role in ('agent', 'retrieval')}
        ports['mcp'] = stack.enter_context(mock_mcp(str(policy), tokens['mcp'], log_path=scratch / 'mcp.log'))
        binding = build_binding('crewai', agent=(ports['agent'], tokens['agent']),
                                retrieval=(ports['retrieval'], tokens['retrieval']),
                                mcp=(ports['mcp'], tokens['mcp']), scratch=str(scratch),
                                tokenizer_cache=str(scratch), max_conversations=1)
        port, ready = stack.enter_context(worker_process(
            [str(sdk), '-B', '-m', 'harness.crewai_server'], binding, cwd=ROOT,
            env=env, timeout=90, on_stopped=records.append, stderr=worker_log))
        sender = 'fixture-conversation'
        start = request(port, '/webhooks/rest/webhook', {'sender': sender, 'message': '/session_start'})
        turn = request(port, '/webhooks/rest/webhook', {'sender': sender, 'message': 'Hello'})
        if not start or not turn or turn[-1].get('text') != 'Hello from the fixture.':
            raise RuntimeError('Unexpected CrewAI fixture conversation')
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            connection.request('GET', f'/conversations/{sender}/engine_tokens')
            response_record = connection.getresponse()
            usage = json.loads(response_record.read())
            if response_record.status != 200 or usage.get('prompt', 0) < 20:
                raise RuntimeError('CrewAI agent usage was not recorded')
        finally:
            connection.close()
    if not records or records[0].get('policy_shutdown', {}).get('state') != 'stopped':
        raise RuntimeError('Missing policy shutdown receipt')
    print(json.dumps({'framework': 'crewai', 'provider_calls': 0, 'ready': ready,
                      'worker_shutdown': records[0]}))


if __name__ == '__main__':
    main()
