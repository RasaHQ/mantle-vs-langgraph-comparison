"""Run the native LiveKit fixture with audited Python network events restricted to loopback."""
import asyncio
import json
import sys


def restrict_network(event, args):
    if event in {'socket.connect', 'socket.sendto'}:
        address = args[1]
        if not isinstance(address, tuple) or not address or address[0] != '127.0.0.1':
            raise RuntimeError('The LiveKit fixture permits only IPv4 loopback connections')
    elif event == 'socket.getaddrinfo' and args[0] != '127.0.0.1':
        raise RuntimeError('The LiveKit fixture permits only IPv4 loopback resolution')


def main():
    sys.addaudithook(restrict_network)
    from agents.livekit.qualify import qualify
    print(json.dumps(asyncio.run(qualify())))


if __name__ == '__main__':
    main()
