"""Run the native Deep Agents scripted qualification without provider access."""
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]

# Install the guard before importing pytest or any adapter dependencies.
BOOTSTRAP = r'''
import sys
def deny(event, args):
    if event in {"socket.connect", "socket.connect_ex", "socket.sendto", "socket.getaddrinfo"}:
        raise RuntimeError("Network access is disabled for the Deep Agents fixture")
sys.addaudithook(deny)
import pytest
raise SystemExit(pytest.main(["-q", "-p", "no:cacheprovider", "agents/deepagents/test_session.py", "agents/deepagents/test_server.py", "harness/test_deepagents_route.py"]))
'''


def exercise_deepagents():
    python = ROOT / '.venv-deepagents' / 'bin' / 'python'
    if not python.is_file():
        raise RuntimeError('Deep Agents environment missing; run ./setup.sh --adapters first')
    env = {key: os.environ[key] for key in ('PATH', 'TMPDIR', 'SYSTEMROOT') if key in os.environ}
    env.update(PYTHONPATH=os.pathsep.join((str(ROOT), str(ROOT / 'harness'), str(ROOT / 'agents/langgraph_native'))),
               PYTHONDONTWRITEBYTECODE='1', PYTEST_DISABLE_PLUGIN_AUTOLOAD='1',
               LITELLM_LOCAL_MODEL_COST_MAP='True')
    result = subprocess.run([str(python), '-B', '-c', BOOTSTRAP], cwd=ROOT, env=env, timeout=120)
    if result.returncode:
        raise RuntimeError('Deep Agents scripted qualification failed')
