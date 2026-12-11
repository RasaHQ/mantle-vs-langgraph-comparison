"""Loopback OpenAI relay; upstream creation is injected for offline tests."""
from contextlib import contextmanager
import hmac
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import threading

ROUTES = frozenset({'/v1/responses', '/v1/chat/completions', '/v1/embeddings'})
MAX_REQUEST = 1024 * 1024


@contextmanager
def provider_gateway(capability, api_key, *, role, admit, connection_factory=None):
    """Relay allowed POST routes; the worker sees only a loopback capability."""
    if (not isinstance(capability, str) or len(capability) < 24
            or not isinstance(api_key, str) or not api_key):
        raise ValueError('A gateway capability and provider key are required')
    if role not in {'agent', 'retrieval'} or not callable(admit):
        raise ValueError('A role and admission callback are required')
    if connection_factory is None:
        connection_factory = lambda: http.client.HTTPSConnection('api.openai.com', timeout=60)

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
            if not hmac.compare_digest(self.headers.get('Authorization', ''), 'Bearer ' + capability):
                self.fail(401)
                return
            if self.path not in ROUTES:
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
                self.fail(400)
                return
            try:
                if admit(role, self.path, payload) is not True:
                    self.fail(403)
                    return
            except Exception:
                self.fail(403)
                return
            upstream = None
            try:
                upstream = connection_factory()
                upstream.request('POST', self.path, body, {
                    'Authorization': 'Bearer ' + api_key,
                    'Content-Type': 'application/json',
                })
                response = upstream.getresponse()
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
            except (OSError, http.client.HTTPException):
                self.close_connection = True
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
        if thread.is_alive():
            raise RuntimeError('provider gateway did not stop')
