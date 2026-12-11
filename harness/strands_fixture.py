"""Run the real Strands worker for one scripted conversation, with no provider.

The worker starts exactly as ./run.sh strands starts it (same module, same
--stock-suite binding, the shared mock MCP server and a verified tokenizer
cache). The agent route is a loopback Responses stream that replays a fixed
bill-inquiry script; the retrieval route returns fixed embeddings. Nothing
leaves the machine and no key is read.
"""
import argparse
from contextlib import ExitStack, contextmanager
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import os
from pathlib import Path
import secrets
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'harness'))

from adapter_bindings import build_binding  # noqa: E402
from adapter_mcp import mock_mcp  # noqa: E402
from adapter_process import worker_process  # noqa: E402

TOKENIZER_NAME = '9b5ad71b2ce5302211f9c61530b329a4922fc6a4'
TOKENIZER_SHA256 = '223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7'

USER_TEXT = 'How much is my mobile bill, and when is it due?'
SCRIPT = (
    ('transfer_to_bill_inquiry', {}),
    ('get_current_bill', {}),
    'Your mobile bill is $142.50, due July 15.',
)
USAGE = {'input_tokens': 20, 'output_tokens': 8, 'total_tokens': 28,
         'input_tokens_details': {'cached_tokens': 2},
         'output_tokens_details': {'reasoning_tokens': 0}}


class ResponsesScript:
    """Replay SCRIPT as Responses stream events and check each request."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.pending = None
        self.results = {}
        self.requests = 0
        self.lock = threading.Lock()

    def events(self, body):
        with self.lock:
            if ((body.get('model'), body.get('reasoning', {}).get('effort'), body.get('stream'),
                 body.get('parallel_tool_calls')) != ('gpt-5.2', 'none', True, False)):
                raise ValueError('Strands changed the reference model settings')
            if self.pending:
                call_id, name = self.pending
                outputs = [item for item in body.get('input', [])
                           if isinstance(item, dict) and item.get('type') == 'function_call_output'
                           and item.get('call_id') == call_id]
                if len(outputs) != 1:
                    raise ValueError('Strands did not return the scripted tool result')
                self.results[name] = outputs[0]['output']
                self.pending = None
            if not self.steps:
                raise ValueError('Unexpected extra model request')
            step = self.steps.pop(0)
            self.requests += 1
            index = self.requests
            visible = {tool.get('name') for tool in body.get('tools', [])}
            response = {'id': f'resp_fixture_{index}', 'object': 'response', 'created_at': 1,
                        'model': 'gpt-5.2', 'status': 'in_progress', 'output': []}
            events = [{'type': 'response.created', 'sequence_number': 0, 'response': response}]
            if isinstance(step, tuple):
                name, arguments = step
                if name not in visible:
                    raise ValueError(f'Strands did not offer the scripted tool {name}')
                item_id, call_id = f'fc_fixture_{index}', f'call_fixture_{index}'
                self.pending = (call_id, name)
                item = {'type': 'function_call', 'id': item_id, 'call_id': call_id, 'name': name,
                        'arguments': json.dumps(arguments), 'status': 'completed'}
                events += [
                    {'type': 'response.output_item.added', 'sequence_number': 1, 'output_index': 0,
                     'item': {**item, 'arguments': '', 'status': 'in_progress'}},
                    {'type': 'response.function_call_arguments.done', 'sequence_number': 2,
                     'output_index': 0, 'item_id': item_id, 'name': name, 'arguments': item['arguments']},
                ]
            else:
                item = {'type': 'message', 'id': f'msg_fixture_{index}', 'role': 'assistant',
                        'status': 'completed', 'content': [{'type': 'output_text', 'text': step,
                                                            'annotations': []}]}
                events.append({'type': 'response.output_text.delta', 'sequence_number': 1,
                               'output_index': 0, 'content_index': 0, 'item_id': item['id'],
                               'delta': step, 'logprobs': []})
            events.append({'type': 'response.completed', 'sequence_number': len(events),
                           'response': {**response, 'status': 'completed', 'output': [item],
                                        'usage': USAGE}})
            return events


@contextmanager
def scripted_route(capability, script, requests):
    """Loopback route: Responses as an event stream, embeddings as JSON."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_args):
            pass

        def reply(self, status, payload, content_type='application/json'):
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(status)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + capability):
                return self.reply(401, {'error': 'unauthorized'})
            try:
                length = int(self.headers.get('Content-Length', '-1'))
                if not 0 <= length <= 4 * 1024 * 1024:
                    raise ValueError('invalid length')
                body = json.loads(self.rfile.read(length))
                requests.append(self.path)
                if self.path == '/v1/embeddings':
                    values = body['input']
                    values = [values] if isinstance(values, str) else values
                    return self.reply(200, {
                        'object': 'list', 'model': body['model'],
                        'data': [{'object': 'embedding', 'index': i, 'embedding': [1.0, 0.0]}
                                 for i in range(len(values))],
                        'usage': {'prompt_tokens': 0, 'total_tokens': 0}})
                if self.path == '/v1/responses' and script is not None:
                    stream = b''.join(
                        f'event: {event["type"]}\ndata: {json.dumps(event)}\n\n'.encode()
                        for event in script.events(body))
                    return self.reply(200, stream, 'text/event-stream')
                return self.reply(404, {'error': 'unknown route'})
            except (ValueError, TypeError, KeyError) as error:
                script_error.append(str(error))
                return self.reply(400, {'error': {'message': 'invalid fixture request'}})

    script_error = []
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1], script_error
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()


def seed_tokenizer(cache, python):
    """Copy only the verified cl100k bytes from the worker's installed litellm."""
    import hashlib
    import subprocess
    code = ("from importlib.metadata import distribution; "
            "print(distribution('litellm').locate_file("
            "'litellm/litellm_core_utils/tokenizers/" + TOKENIZER_NAME + "'))")
    result = subprocess.run([str(python), '-I', '-c', code], capture_output=True, text=True, timeout=30)
    source = Path(result.stdout.strip()) if result.returncode == 0 else None
    data = source.read_bytes() if source and source.is_file() else b''
    if hashlib.sha256(data).hexdigest() != TOKENIZER_SHA256:
        raise RuntimeError('Verified cl100k tokenizer is missing from .venv-strands; run ./setup.sh --adapters')
    (Path(cache) / TOKENIZER_NAME).write_bytes(data)


def call(port, method, path, payload=None):
    connection = http.client.HTTPConnection('127.0.0.1', port, timeout=60)
    try:
        if payload is None:
            connection.request(method, path)
        else:
            connection.request(method, path, json.dumps(payload), {'Content-Type': 'application/json'})
        reply = connection.getresponse()
        body = reply.read()
        if reply.status != 200:
            raise RuntimeError(f'Strands worker returned HTTP {reply.status} for {path}')
        return json.loads(body)
    finally:
        connection.close()


def exercise(scratch):
    scratch = Path(scratch).resolve(strict=True)
    if not scratch.is_dir() or any(scratch.iterdir()):
        raise ValueError('Use an empty existing scratch directory')
    worker_python = ROOT / '.venv-strands' / 'bin' / 'python'
    mcp_python = ROOT / '.venv-langgraph' / 'bin' / 'python'
    if not worker_python.is_file() or not mcp_python.is_file():
        raise RuntimeError('Run ./setup.sh --adapters first')
    work, tokenizer = scratch / 'worker', scratch / 'tokenizer'
    work.mkdir()
    tokenizer.mkdir()
    seed_tokenizer(tokenizer, worker_python)
    caps = {name: secrets.token_hex(24) for name in ('agent', 'retrieval', 'mcp')}
    env = {key: os.environ[key] for key in ('PATH', 'HOME', 'LANG') if key in os.environ}
    env.update(PYTHONPATH=f'{ROOT}:{ROOT / "agents" / "langgraph_native"}', PYTHONDONTWRITEBYTECODE='1',
               LITELLM_LOCAL_MODEL_COST_MAP='True', MCP_BANKING_TOKEN=caps['mcp'], TMPDIR=str(scratch))
    script = ResponsesScript(SCRIPT)
    requests = {'agent': [], 'retrieval': []}
    stopped = []
    with ExitStack() as stack:
        log = stack.enter_context((scratch / 'worker.log').open('x', encoding='utf-8'))
        agent_port, agent_errors = stack.enter_context(scripted_route(caps['agent'], script, requests['agent']))
        retrieval_port, retrieval_errors = stack.enter_context(
            scripted_route(caps['retrieval'], None, requests['retrieval']))
        mcp_port = stack.enter_context(mock_mcp(str(mcp_python), caps['mcp'], log_path=scratch / 'mcp.log'))
        binding = build_binding('strands', agent=(agent_port, caps['agent']),
                                retrieval=(retrieval_port, caps['retrieval']), mcp=(mcp_port, caps['mcp']),
                                scratch=str(work), tokenizer_cache=str(tokenizer), max_conversations=1)
        port, ready = stack.enter_context(worker_process(
            [str(worker_python), '-B', '-m', 'agents.strands.worker', '--stock-suite'], binding,
            cwd=ROOT, env=env, timeout=120, on_stopped=stopped.append, stderr=log))
        if ready.get('profile') != 'strands' or ready.get('shared_mcp') is not True:
            raise RuntimeError('Unexpected Strands ready record')
        if call(port, 'GET', '/status').get('engine_version') != 'strands':
            raise RuntimeError('Unexpected Strands status')
        sender = 'fixture-' + secrets.token_hex(8)
        greeting = call(port, 'POST', '/webhooks/rest/webhook', {'sender': sender, 'message': '/session_start'})
        replies = call(port, 'POST', '/webhooks/rest/webhook', {'sender': sender, 'message': USER_TEXT})
        usage = call(port, 'GET', f'/conversations/{sender}/engine_tokens')
        errors = agent_errors + retrieval_errors
        if errors:
            raise RuntimeError('Scripted route refused a request: ' + '; '.join(errors))
        if not greeting or not replies or replies[-1].get('text') != SCRIPT[-1]:
            raise RuntimeError('Unexpected Strands fixture conversation')
        if script.steps or 'get_current_bill' not in script.results:
            raise RuntimeError('Strands did not follow the scripted bill inquiry')
        if not requests['retrieval']:
            raise RuntimeError('Strands did not build its knowledge index through the retrieval route')
    receipt_name = stopped[0].get('native_receipt') if stopped else None
    if (not stopped or stopped[0].get('state') != 'stopped' or stopped[0].get('conversations') != 1
            or stopped[0].get('shutdown') is not True or receipt_name != 'strands-native-receipt.json'):
        raise RuntimeError('Missing Strands shutdown receipt')
    native = json.loads((work / receipt_name).read_text(encoding='utf-8'))
    calls = [row['tool'] for row in native['native_calls'][sender]]
    if calls != ['transfer_to_bill_inquiry', 'get_current_bill'] or not all(
            row['native_callback'] for row in native['native_calls'][sender]):
        raise RuntimeError('Strands native tool calls differ from the script')
    return {'framework': 'strands', 'provider_calls': 0, 'model_requests': script.requests,
            'retrieval_requests': len(requests['retrieval']), 'native_tool_calls': calls,
            'usage': usage, 'worker_shutdown': stopped[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scratch', type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(exercise(args.scratch)))


if __name__ == '__main__':
    main()
