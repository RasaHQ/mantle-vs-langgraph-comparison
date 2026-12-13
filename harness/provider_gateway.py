"""Loopback OpenAI relay; upstream creation is injected for offline tests."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import itertools
import json
import threading
import time

ROUTES = frozenset({'/v1/responses', '/v1/chat/completions', '/v1/embeddings'})
MAX_REQUEST = 1024 * 1024


@contextmanager
def provider_gateway(capability, api_key, *, role, admit, connection_factory=None, log_path=None):
    """Relay allowed POST routes; the worker sees only a loopback capability.

    With ``log_path``, append one line per request event: when it is relayed, and
    its status, time and size or the error that ended it. A request that started
    but never finished is a hang upstream; none at all means the worker never asked.
    Lines carry the role, route, model and timing only, never a body, header or key.
    """
    if (not isinstance(capability, str) or len(capability) < 24
            or not isinstance(api_key, str) or not api_key):
        raise ValueError('A gateway capability and provider key are required')
    if role not in {'agent', 'retrieval'} or not callable(admit):
        raise ValueError('A role and admission callback are required')
    if connection_factory is None:
        connection_factory = lambda: http.client.HTTPSConnection('api.openai.com', timeout=60)
    log_file = open(log_path, 'a', encoding='utf-8') if log_path is not None else None
    log_lock = threading.Lock()
    numbers = itertools.count(1)

    def note(number, path, event):
        if log_file is None:
            return
        stamp = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3] + 'Z'
        with log_lock:
            try:
                log_file.write(f'{stamp} {role} #{number} POST {path} {event}\n')
                log_file.flush()
            except (OSError, ValueError):
                pass  # logging must never break a relay

    class Handler(BaseHTTPRequestHandler):
        protocol_version = 'HTTP/1.1'

        def log_message(self, *_args):
            pass

        def fail(self, status):
            self.send_response(status)
            self.send_header('Content-Length', '0')
            self.send_header('Connection', 'close')
            self.end_headers()
            self.close_connection = True

        def do_POST(self):
            number = next(numbers)
            # Only a registered route is logged by name; anything else is a fixed word.
            path = self.path if self.path in ROUTES else '(unregistered route)'
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + capability):
                note(number, path, 'refused 401 (wrong capability)')
                self.fail(401)
                return
            if self.path not in ROUTES:
                note(number, path, 'refused 404')
                self.fail(404)
                return
            try:
                length = int(self.headers.get('Content-Length', '-1'))
                if not 0 <= length <= MAX_REQUEST:
                    raise ValueError('invalid length')
                body = self.rfile.read(length)
                payload = json.loads(body)
                if not isinstance(payload, dict):
                    raise ValueError('expected object')
                allowed = ({'/v1/responses', '/v1/chat/completions'} if role == 'agent'
                           else {'/v1/embeddings'})
                model = 'gpt-5.2' if role == 'agent' else 'text-embedding-3-large'
                if self.path not in allowed or payload.get('model') != model:
                    raise ValueError('request does not match the registered route')
                if role == 'agent':
                    reasoning = (payload.get('reasoning', {}).get('effort')
                                 if self.path == '/v1/responses' and isinstance(payload.get('reasoning'), dict)
                                 else payload.get('reasoning_effort'))
                    if reasoning != 'none':
                        raise ValueError('request does not match the registered reasoning effort')
            except (ValueError, TypeError, UnicodeError):
                note(number, path, 'refused 400 (body, route, model or reasoning does not match)')
                self.fail(400)
                return
            try:
                if admit(role, self.path, payload) is not True:
                    note(number, path, 'refused 403 (not admitted)')
                    self.fail(403)
                    return
            except Exception:
                note(number, path, 'refused 403 (admission failed)')
                self.fail(403)
                return
            upstream = None
            started = time.monotonic()
            sent = 0
            status = None
            note(number, path, f'relayed model={payload.get("model")} stream={payload.get("stream") is True}')
            try:
                upstream = connection_factory()
                upstream.request('POST', self.path, body, {
                    'Authorization': 'Bearer ' + api_key,
                    'Content-Type': 'application/json',
                })
                response = upstream.getresponse()
                status = response.status
                self.send_response(response.status)
                content_type = response.getheader('Content-Type')
                if content_type:
                    self.send_header('Content-Type', content_type)
                # Close-delimited streaming preserves both SSE and JSON bodies.
                self.send_header('Connection', 'close')
                self.end_headers()
                self.close_connection = True
                read_chunk = getattr(response, 'read1', response.read)
                while True:
                    chunk = read_chunk(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    self.wfile.flush()
                    sent += len(chunk)
                note(number, path, f'done {status} in {time.monotonic() - started:.1f}s, {sent} bytes')
            except (OSError, http.client.HTTPException) as exc:
                self.close_connection = True
                note(number, path, f'failed {type(exc).__name__} after {time.monotonic() - started:.1f}s '
                                   f'(upstream status {status}, {sent} bytes relayed)')
            finally:
                if upstream is not None:
                    upstream.close()

    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        thread.join(timeout=3)
        server.server_close()
        if log_file is not None:
            log_file.close()
        if thread.is_alive():
            raise RuntimeError('provider gateway did not stop')
