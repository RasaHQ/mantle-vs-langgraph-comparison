"""Adapt the Pipecat server to the shared inherited-listener lifecycle."""
import argparse
import asyncio
import json
import socket
import sys


async def run(listener, binding):
    import uvicorn
    from agents.pipecat.server import serve

    original_server = uvicorn.Server

    class SupervisedServer(original_server):
        async def serve(self, sockets=None):
            task = asyncio.create_task(super().serve(sockets=[listener]))
            try:
                while not self.started:
                    if task.done():
                        await task
                        raise RuntimeError('Pipecat exited before startup')
                    await asyncio.sleep(0.05)
                print(json.dumps({'state': 'ready'}), flush=True)
                loop = asyncio.get_running_loop()
                def stop_on_input():
                    loop.remove_reader(sys.stdin.fileno())
                    self.should_exit = True
                loop.add_reader(sys.stdin.fileno(), stop_on_input)
                try:
                    await task
                finally:
                    loop.remove_reader(sys.stdin.fileno())
                print(json.dumps({'state': 'stopped'}), flush=True)
            finally:
                if not task.done():
                    self.should_exit = True
                    await task

    uvicorn.Server = SupervisedServer
    try:
        await serve(listener.getsockname()[1], binding)
    finally:
        uvicorn.Server = original_server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--listener-fd', type=int, required=True)
    args = parser.parse_args()
    binding = json.loads(sys.stdin.readline())
    with socket.socket(fileno=args.listener_fd) as listener:
        if listener.getsockname()[0] != '127.0.0.1':
            raise ValueError('Expected a loopback listener')
        asyncio.run(run(listener, binding))


if __name__ == '__main__':
    main()
