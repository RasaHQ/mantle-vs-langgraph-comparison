"""Agno worker binding and provider-free native fixture entry points."""
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from adapter_bindings import build_binding
from agents.agno.worker import validate_binding


def binding(*, agent, retrieval, mcp, scratch, tokenizer_cache, listener_port, max_conversations=93):
    result = build_binding('agno', agent=agent, retrieval=retrieval, mcp=mcp,
                           scratch=scratch, tokenizer_cache=tokenizer_cache,
                           max_conversations=max_conversations)
    validate_binding(result, listener_port)
    return result


def exercise_fixture(python, *, scratch, timeout=180):
    """Run the native scripted diagnostic, which denies socket access itself."""
    python = Path(python).absolute()
    if not python.is_file():
        raise RuntimeError('Agno environment is missing; run ./setup.sh --adapters')
    scratch = Path(scratch).resolve(strict=True)
    if not scratch.is_dir():
        raise ValueError('scratch must be a directory')
    env = {'PATH': os.defpath, 'HOME': str(scratch), 'TMPDIR': str(scratch),
           'PYTHONDONTWRITEBYTECODE': '1', 'LITELLM_LOCAL_MODEL_COST_MAP': 'True', 'PYTHONPATH': str(ROOT / 'agents' / 'langgraph_native') + os.pathsep + str(ROOT)}
    result = subprocess.run([str(python), '-B', '-m', 'agents.agno.qualify'], cwd=ROOT,
                            env=env, capture_output=True, text=True, timeout=timeout, check=True)
    receipt = json.loads(result.stdout)
    if (receipt.get('scope') != 'provider_free_agno_native_diagnostic'
            or receipt.get('provider_calls') != 0 or len(receipt.get('samples', [])) != 4
            or not all(sample.get('shutdown') is True for sample in receipt['samples'])):
        raise ValueError('Agno fixture returned an incomplete receipt')
    return receipt
