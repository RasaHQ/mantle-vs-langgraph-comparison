"""Run the LangChain turn-bound control without credentials or providers."""
import os
from pathlib import Path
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
    result = subprocess.run([str(python), '-B', '-m', 'unittest', '-v',
                             'agents.langchain.test_turn_bound'],
                            cwd=ROOT, env=env, text=True, capture_output=True, timeout=90)
    if result.returncode or 'Ran 2 tests' not in result.stderr or 'OK' not in result.stderr:
        raise RuntimeError('LangChain scripted turn-bound fixture failed:\n' + result.stderr[-4000:])
    return {'fixture': 'langchain-turn-bound', 'tests': 2, 'provider_calls': 0,
            'worker_lifecycle_exercised': False}
