"""Check pinned environments and run the Pipecat provider-free fixture."""
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from harness.run import installed_versions, lock_pins

ROOT = Path(__file__).resolve().parents[1]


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
    print(f'Pipecat dry run passed without provider calls; receipt: {receipt.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
