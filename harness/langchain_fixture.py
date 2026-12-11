"""Run the LangChain turn-bound control without credentials or providers."""
import os
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def exercise(python):
    """Run the native policy's scripted model and tool boundary tests.

    This validates adapter behavior, but does not prove the worker lifecycle or
    an evaluator run. Those are owned by the shared runner.
    """
    # Keep the virtualenv executable path: resolving its symlink discards the
    # environment and imports packages from the base interpreter instead.
    python = Path(os.path.abspath(python))
    if not python.is_file():
        raise RuntimeError('Install the LangChain environment with ./setup.sh --adapters')
    env = {'PATH': os.defpath, 'PYTHONPATH': os.pathsep.join((str(ROOT), str(ROOT / 'agents/langgraph_native'))),
           'PYTHONDONTWRITEBYTECODE': '1', 'LITELLM_LOCAL_MODEL_COST_MAP': 'True'}
    for name in ('TMPDIR', 'XDG_CACHE_HOME'):
        if name in os.environ:
            env[name] = os.environ[name]
    metadata = subprocess.run(
        [str(python), '-B', '-c',
         'import importlib.metadata as m,json,sys; print(json.dumps({"python": list(sys.version_info[:3]), "packages": [[d.metadata["Name"], d.version] for d in m.distributions()]}))'],
        cwd=ROOT, env=env, text=True, capture_output=True, timeout=30, check=True,
    )
    installed = json.loads(metadata.stdout)
    normalize = lambda name: re.sub(r'[-_.]+', '-', name).lower()
    actual = {normalize(name): version for name, version in installed['packages']}
    expected = {}
    for line in (ROOT / 'requirements/langchain.lock.txt').read_text().splitlines():
        if line and not line.startswith('#'):
            name, version = line.split('==', 1)
            expected[normalize(name)] = version
    if actual != expected or len(actual) != len(installed['packages']):
        raise RuntimeError('LangChain environment does not match requirements/langchain.lock.txt')
    if installed['python'][:2] != [3, 12]:
        raise RuntimeError('LangChain environment requires Python 3.12')
    # The scripted policy tests need no network at all. Refuse socket use in
    # the child even if an SDK or a future test accidentally tries to call out.
    guarded_test = '''import runpy, sys
def deny(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.getaddrinfo"}:
        raise RuntimeError("Network is disabled in the LangChain fixture")
sys.addaudithook(deny)
sys.argv = ["unittest", "-v", "agents.langchain.test_turn_bound"]
runpy.run_module("unittest", run_name="__main__")
'''
    result = subprocess.run([str(python), '-B', '-c', guarded_test],
                            cwd=ROOT, env=env, text=True, capture_output=True, timeout=90)
    if result.returncode or 'Ran 2 tests' not in result.stderr or 'OK' not in result.stderr:
        raise RuntimeError('LangChain scripted turn-bound fixture failed:\n' + result.stderr[-4000:])
    return {'fixture': 'langchain-turn-bound', 'tests': 2, 'provider_calls': 0,
            'python_version': '.'.join(map(str, installed['python'])),
            'worker_lifecycle_exercised': False}
