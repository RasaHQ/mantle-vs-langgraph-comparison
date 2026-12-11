"""Serve the authenticated mock on a listener inherited from the controller."""
import os
import socket
import sys

import uvicorn
from shared_mcp_server.server import app, authenticated_http_app


def main():
    listener = socket.socket(fileno=int(sys.argv[1]))
    server = uvicorn.Server(uvicorn.Config(
        authenticated_http_app(app, os.environ['MCP_BANKING_TOKEN']),
        log_level='warning', access_log=False,
    ))
    server.run(sockets=[listener])


if __name__ == '__main__':
    main()
