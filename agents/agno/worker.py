"""Start an Agno worker on an inherited listener with admitted loopback routes."""

import argparse
import asyncio
from contextlib import redirect_stdout
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import socket
import sys
from tempfile import TemporaryDirectory
import uuid

from .reference_inputs import reference_scenarios


def validate_binding(binding, listener_port):
    gateways = tuple(binding[role]["port"] for role in ("agent", "retrieval"))
    mcp_port = binding["mcp_port"]
    ports = (*gateways, mcp_port, listener_port)
    if any(type(port) is not int or not 1024 <= port <= 65535 for port in ports) or len(set(ports)) != 4:
        raise ValueError("Expected distinct numeric loopback ports")
    capabilities = tuple(binding[role]["capability"] for role in ("agent", "retrieval"))
    if len(set(capabilities)) != 2 or not all(
        re.fullmatch(r"[A-Za-z0-9_.~-]{24,512}", value) for value in capabilities
    ):
        raise ValueError("Expected separate opaque gateway capabilities")
    count = binding["max_conversations"]
    if type(count) is not int or not 1 <= count <= len(reference_scenarios()) * 3:
        raise ValueError("Expected an admitted comparison conversation count")
    for name in ("scratch", "tokenizer_cache"):
        path = Path(binding[name])
        if not path.is_absolute() or path.resolve() != path or not path.is_dir():
            raise ValueError(f"Expected an existing absolute {name} directory")
    return {("127.0.0.1", port) for port in (*gateways, mcp_port)}


def restrict_sockets(addresses):
    def guard(event, args):
        if event in {"socket.connect", "socket.sendto"} and args[1] not in addresses:
            raise RuntimeError("Socket activity outside the admitted loopback routes")
        if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
            raise RuntimeError("Name lookup outside the admitted loopback routes")

    sys.addaudithook(guard)


def require_evaluator_sender(sender):
    raw = sender.removeprefix("sim-")
    try:
        valid = sender.startswith("sim-") and str(uuid.UUID(raw, version=4)) == raw
    except ValueError:
        valid = False
    if not valid:
        from starlette.exceptions import HTTPException

        raise HTTPException(403, "Expected an evaluator conversation identity")


async def serve(listener, binding, stop, emit):
    if (version("agno"), version("openai")) != ("3.1.1", "3.24.0"):
        raise ValueError("Expected the pinned Agno and OpenAI SDKs")
    restrict_sockets(validate_binding(binding, listener.getsockname()[1]))

    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    os.environ["TIKTOKEN_CACHE_DIR"] = binding["tokenizer_cache"]
    import httpx
    from langchain_openai import OpenAIEmbeddings
    from openai import AsyncOpenAI
    from tiktoken import get_encoding
    import uvicorn

    from langgraph_native.config import load_config
    from langgraph_native.knowledge import KnowledgeIndex
    from langgraph_native.llm import Embeddings
    from langgraph_native.service import _bill_tools
    from langgraph_native.usage import UsageLedger

    from .agno_lane import create_agno_app

    def origin(role):
        return f'http://127.0.0.1:{binding[role]["port"]}/v1'

    config = load_config().model_copy(update={
        "mcp_server_url": f'http://127.0.0.1:{binding["mcp_port"]}/mcp/',
    })
    ledger = UsageLedger()

    class RoutedEmbeddings(Embeddings):
        def __init__(self, client):
            self.model = config.embedding_model
            self._ledger = ledger
            self._encoding = get_encoding("cl100k_base")
            self._client = OpenAIEmbeddings(
                model=self.model, base_url=origin("retrieval"),
                api_key=binding["retrieval"]["capability"], max_retries=0,
                http_async_client=client, request_timeout=30,
            )

    sessions = []
    with TemporaryDirectory(dir=binding["scratch"]) as cache:
        async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as transport:
            async with AsyncOpenAI(
                api_key=binding["agent"]["capability"], base_url=origin("agent"),
                max_retries=0, timeout=30, http_client=transport,
            ) as client:
                tools = await _bill_tools(config)
                if "get_current_bill" not in {tool.name for tool in tools}:
                    raise RuntimeError("The shared billing tools are unavailable")
                knowledge = await KnowledgeIndex.build(RoutedEmbeddings(transport), cache_dir=Path(cache))
                app = create_agno_app(
                    client=client, config=config, knowledge=knowledge, mcp_tools=tools,
                    ledger=ledger, sessions=sessions, admit=require_evaluator_sender,
                    max_conversations=binding["max_conversations"],
                )
                server = uvicorn.Server(uvicorn.Config(
                    app, lifespan="on", access_log=False, log_level="warning",
                    timeout_graceful_shutdown=5,
                ))
                task = asyncio.create_task(server.serve(sockets=[listener]))
                try:
                    async with asyncio.timeout(15):
                        while not server.started:
                            if task.done():
                                await task
                                raise RuntimeError("The Agno listener failed to start")
                            await asyncio.sleep(0.01)
                    emit({"state": "ready", "profile": "agno"})
                    await stop()
                finally:
                    server.should_exit = True
                    await asyncio.wait_for(task, timeout=10)
    emit({
        "state": "stopped", "conversations": len(sessions),
        "shutdown": all(session.closed for session in sessions),
        "usage": {session.sender: ledger.payload(session.sender) for session in sessions},
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listener-fd", type=int, required=True)
    args = parser.parse_args()
    binding = json.loads(sys.stdin.buffer.readline(8192))
    stdout = sys.stdout

    def emit(record):
        print(json.dumps(record), file=stdout, flush=True)

    async def stop():
        if await asyncio.to_thread(sys.stdin.buffer.read, 1):
            raise ValueError("Unexpected worker input")

    with socket.socket(fileno=args.listener_fd) as listener, redirect_stdout(sys.stderr):
        if (listener.family != socket.AF_INET or listener.type != socket.SOCK_STREAM
                or listener.getsockname()[0] != "127.0.0.1" or not listener.getsockname()[1]):
            raise ValueError("Expected an inherited IPv4 loopback listener")
        listener.listen()
        asyncio.run(serve(listener, binding, stop, emit))


if __name__ == "__main__":
    main()
