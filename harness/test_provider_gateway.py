import http.client
import unittest
from provider_gateway import provider_gateway


class Response:
    status = 200
    def __init__(self): self.parts = iter([b'data: first\n\n', b'data: done\n\n', b''])
    def getheader(self, name): return 'text/event-stream' if name == 'Content-Type' else None
    def read(self, _size): return next(self.parts)


class Connection:
    def __init__(self, calls): self.calls = calls
    def request(self, method, path, body, headers): self.calls.append((method, path, body, headers))
    def getresponse(self): return Response()
    def close(self): pass


class ProviderGatewayTests(unittest.TestCase):
    def test_relays_stream_and_rejects_bad_capability(self):
        calls = []
        key = 'x' * 32
        with provider_gateway(key, 'fixture-key', connection_factory=lambda: Connection(calls)) as port:
            for capability, expected in [('wrong', 401), (key, 200)]:
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                conn.request('POST', '/v1/responses', '{}', {'Authorization': 'Bearer ' + capability})
                response = conn.getresponse()
                self.assertEqual(response.status, expected)
                data = response.read()
                if expected == 200: self.assertEqual(data, b'data: first\n\ndata: done\n\n')
                conn.close()
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][3]['Authorization'], 'Bearer fixture-key')
