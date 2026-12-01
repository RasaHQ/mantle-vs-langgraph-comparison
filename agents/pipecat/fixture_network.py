"""Loopback-only listeners for the offline qualification."""

import asyncio
from contextlib import contextmanager
import socket
import sys


def deny_other_sockets(addresses):
    """Limit Python socket activity to the owned fixture listeners."""

    def audit(event, args):
        if event in {"socket.connect", "socket.sendto"} and args[1] not in addresses:
            raise RuntimeError("Socket activity outside owned synthetic listeners")
        if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
            raise RuntimeError("Name lookup outside owned synthetic listeners")

    sys.addaudithook(audit)


@contextmanager
def listener():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        yield sock


@contextmanager
def control_server(app):
    import uvicorn

    class ControlServer(uvicorn.Server):
        @contextmanager
        def capture_signals(self):
            yield

    server = ControlServer(uvicorn.Config(app, lifespan="on", access_log=False,
                                          log_level="warning", timeout_graceful_shutdown=5))
    try:
        yield server
    finally:
        server.should_exit = True


async def wait_for_server(server, task):
    async with asyncio.timeout(5):
        while not server.started:
            if task.done():
                await task
                raise RuntimeError("A synthetic listener did not start")
            await asyncio.sleep(0.01)
