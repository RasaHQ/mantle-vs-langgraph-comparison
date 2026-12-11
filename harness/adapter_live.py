"""Start native adapter services and run the stock evaluator."""
import argparse
import asyncio
from contextlib import ExitStack
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import shutil
import sys
import tempfile

from adapter_lifecycle import run_worker_evaluation
from adapter_mcp import mock_mcp
from provider_gateway import provider_gateway
from run import REPO, git_commit, prepare_environment, route_harness_logs, stage

RECORDED_COST = {
    'agno': (10.81, False), 'crewai': (11.59, True), 'deepagents': (12.52, True),
    'langchain': (11.99, False), 'pipecat': (9.20, True), 'strands': (10.65, True),
    'livekit': (8.49, True),
}

WORKERS = {
    'agno': 'agents.agno.worker', 'crewai': 'harness.crewai_server',
    'deepagents': 'agents.deepagents.server', 'langchain': 'agents.langchain.worker',
    'livekit': 'agents.livekit.server', 'pipecat': 'harness.pipecat_worker',
    'strands': 'agents.strands.worker',
}



async def execute(framework, *, project, scratch, tokenizer, log_dir, timestamp, runs,
                  max_conversations, api_key, evaluate=None, mcp=mock_mcp,
                  gateway=provider_gateway, runner=run_worker_evaluation, worker_python=None,
                  admit_request=None):
    """Launch loopback services, a native worker and the stock evaluator."""
    if admit_request is None:
        admit_request = lambda *_: True
    if not callable(admit_request):
        raise ValueError('Expected a request callback')
    caps = {name: secrets.token_hex(24) for name in ('agent', 'retrieval', 'mcp')}
    python = Path(worker_python) if worker_python is not None else REPO / ('.venv-' + framework) / 'bin' / 'python'
    if not python.is_file():
        raise ValueError(f'{python} is missing; run ./setup.sh --adapters')
    env = {key: os.environ[key] for key in ('PATH', 'HOME', 'TMPDIR', 'LANG') if key in os.environ}
    env.update(PYTHONPATH=f'{REPO}:{REPO / "agents" / "langgraph_native"}',
               PYTHONDONTWRITEBYTECODE='1', LITELLM_LOCAL_MODEL_COST_MAP='True')
    records = []
    shutdown_file = log_dir / 'worker-shutdown.json'
    shutdown_file.write_text('{"state": "unknown"}\n', encoding='utf-8')
    def record_shutdown(record):
        records.append(record)
        temporary = log_dir / 'worker-shutdown.pending'
        temporary.write_text(json.dumps(record, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, shutdown_file)
    with ExitStack() as stack:
        ports = {role: stack.enter_context(gateway(caps[role], api_key, role=role,
                    admit=admit_request)) for role in ('agent', 'retrieval')}
        ports['mcp'] = stack.enter_context(mcp(sys.executable, caps['mcp'], log_path=log_dir / 'mcp.log'))
        kwargs = dict(worker_argv=[str(python), '-B', '-m', WORKERS[framework]], worker_env=env,
                      root=REPO, project=project, timestamp=timestamp, runs=runs,
                      routes={role: (ports[role], caps[role]) for role in ports},
                      scratch=scratch, tokenizer_cache=tokenizer, max_conversations=max_conversations,
                      record_shutdown=record_shutdown)
        if evaluate is not None:
            kwargs['evaluate'] = evaluate
        await runner(framework, **kwargs)
    return records


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('framework', choices=sorted(WORKERS))
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--results-dir', type=Path)
    args = parser.parse_args()
    prepare_environment()
    worker_python = REPO / ('.venv-' + args.framework) / 'bin' / 'python'
    if not worker_python.is_file():
        parser.error(f'{worker_python} is missing; run ./setup.sh --adapters')
    cost, lower_bound = RECORDED_COST[args.framework]
    estimate = cost / 93 if args.smoke else cost
    label = 'recorded lower bound' if lower_bound else 'recorded estimate'
    print(f'{label}: ${estimate:.3f} for this run; actual cost may differ', flush=True)
    timestamp = datetime.now(timezone.utc).strftime('%Y-%m-%d_%H-%M-%S-%f')
    result_root = (args.results_dir or (REPO / ('logs/smoke' if args.smoke else 'results'))).resolve()
    out = result_root / args.framework / timestamp
    log_dir = REPO / 'logs' / f'{args.framework}_{timestamp}'
    log_dir.mkdir(parents=True, exist_ok=False)
    route_harness_logs(log_dir / 'harness.log')
    runs = 1 if args.smoke else 3
    with tempfile.TemporaryDirectory(prefix='adapter-', dir=log_dir) as directory:
        root = Path(directory).resolve()
        project, scratch, tokenizer = (root / name for name in ('project', 'scratch', 'tokenizer'))
        for path in (project, scratch, tokenizer): path.mkdir()
        stage(project, ['order_status_happy_path'] if args.smoke else None)
        records = asyncio.run(execute(args.framework, project=project, scratch=scratch,
            tokenizer=tokenizer, log_dir=log_dir, timestamp=timestamp, runs=runs,
            max_conversations=1 if args.smoke else 93, api_key=os.environ['OPENAI_API_KEY']))
        source = project / 'eval' / 'results' / timestamp
        if not source.is_dir():
            raise RuntimeError('Evaluator produced no results')
        shutil.copytree(source, out, ignore=shutil.ignore_patterns('.summary.lock'))
    (out / 'run_info.json').write_text(json.dumps({'framework': args.framework,
        'repo_commit': git_commit(), 'runs_per_scenario': runs, 'smoke': args.smoke,
        'worker_shutdown': records}, indent=2) + '\n', encoding='utf-8')
    print(f'Results: {out}')


if __name__ == '__main__':
    main()
