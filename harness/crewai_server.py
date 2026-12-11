"""Serve the CrewAI adapter and own its separate reference-policy process."""
import argparse
import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager, redirect_stdout
import json
import os
from pathlib import Path
import socket
import sys

from harness.crewai_contract import validate_binding
from harness.crewai_policy_process import policy_process

ROOT = Path(__file__).resolve().parents[1]


async def serve(listener, binding, emit):
    from agents.deepagents.server import restrict_sockets
    restrict_sockets(validate_binding(binding, listener.getsockname()[1]))
    os.environ.update(CREWAI_DISABLE_TELEMETRY='true', OTEL_SDK_DISABLED='true',
                      LITELLM_LOCAL_MODEL_COST_MAP='True', TIKTOKEN_CACHE_DIR=binding['tokenizer_cache'],
                      TMPDIR=binding['scratch'],
                      XDG_CACHE_HOME=binding['scratch'], CREWAI_STORAGE_DIR=binding['scratch'])
    import uvicorn
    from agents.crewai.policy_bridge import RemoteReferencePolicy
    from agents.crewai.service import SenderBinding, crewai_stock_app

    child_env = {name: value for name, value in os.environ.items()
                 if name not in {'OPENAI_API_KEY', 'RASA_LICENSE'}}
    child_env['PYTHONPATH'] = os.pathsep.join((str(ROOT), str(ROOT / 'agents/langgraph_native')))
    argv = [binding['policy_python'], '-B', '-m', 'harness.crewai_policy_worker']
    usage, observations, recorded, senders = {}, defaultdict(list), defaultdict(int), set()
    async with policy_process(argv, cwd=ROOT, env=child_env, timeout=60, require_receipt=True,
                              stderr=sys.stderr) as child:
        ready = await child.exchange(binding)
        if ready != {'state': 'ready'}:
            raise RuntimeError('Policy process did not report readiness')

        @asynccontextmanager
        async def open_sender(sender):
            if sender in senders or len(senders) >= binding['max_conversations']:
                raise ValueError('Unexpected or excess conversation')
            senders.add(sender)

            def policy_factory(sender_id, observe, note):
                async def exchange(operation):
                    pending = observations[sender_id][recorded[sender_id]:]
                    result = await child.exchange({'sender': sender_id, 'operation': operation,
                                                   'agent_usage': pending})
                    recorded[sender_id] += len(pending)
                    usage[sender_id] = result.pop('usage')
                    return result

                async def close():
                    return None

                return RemoteReferencePolicy(exchange, close, observe, note)

            origin = f"http://127.0.0.1:{binding['agent']['port']}/v1"
            yield SenderBinding(origin, binding['agent']['capability'], policy_factory,
                                lambda row: observations[sender].append(row))

        def usage_payload(sender):
            payload = dict(usage.get(sender, {'status': 'not_found', 'session_id': sender}))
            if recorded[sender] != len(observations[sender]):
                payload.update(cost=None, cost_status='partial', unknown_agent_usage=True)
            return payload

        app = crewai_stock_app(open_sender, usage_payload)
        server = uvicorn.Server(uvicorn.Config(app, lifespan='on', access_log=False,
                                               log_level='warning', timeout_graceful_shutdown=5))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(60):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError('CrewAI listener failed to start')
                    await asyncio.sleep(.01)
            emit({'state': 'ready', 'profile': 'crewai'})
            if await asyncio.to_thread(sys.stdin.buffer.read, 1):
                raise ValueError('Unexpected worker input')
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)
    emit({'state': 'stopped', 'conversations': len(senders), 'policy_shutdown': child.receipt,
          'agent_responses': sum(map(len, observations.values()))})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--listener-fd', type=int, required=True)
    args = parser.parse_args()
    raw = sys.stdin.buffer.readline(8193)
    if not raw.endswith(b'\n') or len(raw) > 8192:
        raise ValueError('Expected a bounded worker binding')
    binding = json.loads(raw)
    stdout = sys.stdout

    def emit(record):
        print(json.dumps(record), file=stdout, flush=True)

    with socket.socket(fileno=args.listener_fd) as listener, redirect_stdout(sys.stderr):
        if listener.family != socket.AF_INET or listener.getsockname()[0] != '127.0.0.1':
            raise ValueError('Expected an inherited IPv4 loopback listener')
        asyncio.run(serve(listener, binding, emit))


if __name__ == '__main__':
    main()
