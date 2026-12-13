import http.client
import json
import unittest
from fixture_gateway import fixture_gateway


class GatewayTests(unittest.TestCase):
    def test_routes_and_capability(self):
        seen = []
        def reply(path, payload):
            seen.append((path, payload))
            return {'fixture': path}
        key = 'x' * 32
        with fixture_gateway(key, reply) as port:
            for path in ('/v1/responses', '/v1/chat/completions', '/v1/embeddings'):
                conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                conn.request('POST', path, '{}', {'Authorization': 'Bearer ' + key})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())['fixture'], path)
                conn.close()
            conn = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
            conn.request('POST', '/v1/responses', '{}', {'Authorization': 'Bearer wrong'})
            response = conn.getresponse()
            self.assertEqual(response.status, 401)
            response.read()
            conn.close()
        self.assertEqual(len(seen), 3)
