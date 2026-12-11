"""Exercise the Pipecat lifecycle adapter without SDKs or provider access."""
import os
from pathlib import Path
import socket
import sys
import unittest

from adapter_process import worker_process

ROOT = Path(__file__).resolve().parents[1]
FAKE_SERVER = r'''
import asyncio, sys, types
uvicorn = types.ModuleType('uvicorn')
class Server:
    def __init__(self): self.started = False; self.should_exit = False
    async def serve(self, sockets=None):
        assert len(sockets) == 1 and sockets[0].getsockname()[0] == '127.0.0.1'
        self.started = True
        while not self.should_exit: await asyncio.sleep(.01)
uvicorn.Server = Server
sys.modules['uvicorn'] = uvicorn
module = types.ModuleType('agents.pipecat.server')
async def serve(port, binding):
    assert binding == {'fixture': 'scripted'} and port > 0
    await uvicorn.Server().serve()
module.serve = serve
sys.modules['agents.pipecat.server'] = module
from harness.pipecat_worker import main
main()
'''


class PipecatWorkerTests(unittest.TestCase):
    def test_inherited_socket_ready_and_clean_shutdown(self):
        records = []
        with worker_process([sys.executable, '-c', FAKE_SERVER], {'fixture': 'scripted'},
                            cwd=ROOT, env=dict(os.environ), timeout=3,
                            on_stopped=records.append) as (port, ready):
            self.assertEqual(ready, {'state': 'ready'})
            with socket.create_connection(('127.0.0.1', port), timeout=2):
                pass
        self.assertEqual(records, [{'state': 'stopped'}])
        with socket.socket() as probe:
            self.assertNotEqual(probe.connect_ex(('127.0.0.1', port)), 0)


if __name__ == '__main__':
    unittest.main()
