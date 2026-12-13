"""Check pinned environments and run the Pipecat provider-free fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
from contextlib import ExitStack
from urllib.request import urlopen

from harness.adapter_bindings import build_binding
from harness.adapter_mcp import mock_mcp
from harness.adapter_process import worker_process
from harness.fixture_gateway import fixture_gateway

from harness.run import installed_versions, lock_pins

ROOT = Path(__file__).resolve().parents[1]


def check_worker(receipt_dir, env):
    keys = {name: uuid4().hex for name in ('agent', 'retrieval', 'mcp')}
    def embedding(path, request):
        if path != '/v1/embeddings' or not isinstance(request.get('input'), list):
            raise ValueError('Unexpected scripted request')
        return {'object': 'list', 'model': request['model'],
                'data': [{'object': 'embedding', 'index': i, 'embedding': [1.0, 0.0]}
                         for i, _ in enumerate(request['input'])],
                'usage': {'prompt_tokens': 1, 'total_tokens': 1}}
    def no_agent_calls(path, request):
        raise ValueError('No agent calls expected during startup')
    with ExitStack() as stack:
        agent = stack.enter_context(fixture_gateway(keys['agent'], no_agent_calls))
        retrieval = stack.enter_context(fixture_gateway(keys['retrieval'], embedding))
        mcp = stack.enter_context(mock_mcp(ROOT / '.venv-rasa/bin/python', keys['mcp'],
                                           log_path=receipt_dir / f'{uuid4().hex}.mcp.log'))
        binding = build_binding('pipecat', agent=(agent, keys['agent']),
                                retrieval=(retrieval, keys['retrieval']), mcp=(mcp, keys['mcp']),
                                scratch=ROOT, tokenizer_cache=ROOT)
        records = []
        worker = [str(ROOT / '.venv-pipecat/bin/python'), '-m', 'harness.pipecat_worker']
        with worker_process(worker, binding, cwd=ROOT, env=env, timeout=45,
                            on_stopped=records.append) as (port, _):
            with urlopen(f'http://127.0.0.1:{port}/status', timeout=5) as response:
                if json.load(response).get('engine_version') != 'pipecat':
                    raise RuntimeError('Unexpected Pipecat worker status')
        if records != [{'state': 'stopped'}]:
            raise RuntimeError('Pipecat worker did not shut down cleanly')


def main():
    for name in ('pipecat', 'rasa'):
        python = ROOT / f'.venv-{name}' / 'bin' / 'python'
        if not python.is_file():
            raise SystemExit(f'Missing {python}; run ./setup.sh --adapters first')
        pins = lock_pins(ROOT / 'requirements' / f'{name}.lock.txt')
        have = installed_versions(python)
        wrong = [f'{pkg}: expected {version}, found {have.get(pkg, "missing")}'
                 for pkg, version in pins.items() if have.get(pkg) != version]
        if wrong:
            raise SystemExit(f'{name} environment differs from its lock: ' + '; '.join(wrong[:10]))
    receipt_dir = ROOT / 'logs' / 'pipecat-dry-run'
    receipt_dir.mkdir(parents=True, exist_ok=True)
    receipt = receipt_dir / f'{uuid4().hex}.json'
    env = {'PATH': os.defpath, 'LITELLM_LOCAL_MODEL_COST_MAP': 'True',
           'PYTHONPATH': f'{ROOT}:{ROOT / "agents" / "langgraph_native"}',
           'PYTHONDONTWRITEBYTECODE': '1'}
    for name in ('TMPDIR', 'XDG_CACHE_HOME', 'HF_HOME'):
        if name in os.environ:
            env[name] = os.environ[name]
    subprocess.run([str(ROOT / '.venv-pipecat/bin/python'), '-m', 'agents.pipecat.qualify',
                    '--receipt', str(receipt), '--evaluator-python',
                    str(ROOT / '.venv-rasa/bin/python')], cwd=ROOT, env=env, check=True)
    data = json.loads(receipt.read_text())
    if data.get('status') != 'passed' or data.get('provider_calls') != 0:
        raise RuntimeError('Pipecat fixture did not pass without provider calls')
    check_worker(receipt_dir, env)
    print(f'Pipecat dry run passed without provider calls; receipt: {receipt.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
