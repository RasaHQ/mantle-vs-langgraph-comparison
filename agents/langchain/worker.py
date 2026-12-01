"""Serve the stock launcher over an inherited listener and metered routes."""

import argparse
import asyncio
from contextlib import contextmanager, redirect_stdout
from importlib import metadata
import json
import os
from pathlib import Path
import re
import socket
import sys
from tempfile import TemporaryDirectory


def decode_binding(raw):
    binding = json.loads(raw)
    port_names = ("gateway_port", "retrieval_port", "mcp_port")
    key_names = ("capability", "retrieval_key", "mcp_token")
    if not isinstance(binding, dict) or set(binding) != {*port_names, *key_names, "scratch", "tokenizer_cache"}:
        raise ValueError("Expected the model, retrieval and mock MCP routes")
    ports = [binding[name] for name in port_names]
    if any(type(port) is not int or not 0 < port < 65536 for port in ports) or len(set(ports)) != 3:
        raise ValueError("Expected distinct loopback ports")
    keys = [binding[name] for name in key_names]
    if (any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{1,512}", key) for key in keys)
            or any(len(key) < 24 for key in keys[:2]) or len(set(keys)) != 3):
        raise ValueError("Expected separate route capabilities")
    for name in ("scratch", "tokenizer_cache"):
        if not isinstance(binding[name], str):
            raise ValueError("Expected absolute scratch and tokenizer paths")
        path = Path(binding[name])
        if not path.is_absolute() or path.resolve() != path or not path.is_dir():
            raise ValueError("Expected an owned scratch and tokenizer directory")
    return binding


def allow_routes(binding):
    allowed = {("127.0.0.1", binding[name]) for name in ("gateway_port", "retrieval_port", "mcp_port")}

    def audit(event, args):
        if event in {"socket.connect", "socket.sendto"} and args[1] not in allowed:
            raise RuntimeError("Socket destination is outside the admitted routes")
        if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
            raise RuntimeError("Name lookup is outside the admitted routes")

    sys.addaudithook(audit)


def record_model_usage(ledger, sender, response, node):
    from langgraph_native.usage import Generation

    usage = response.usage_metadata or {}
    prompt, completion = usage.get("input_tokens"), usage.get("output_tokens")
    if type(prompt) is not int or type(completion) is not int or prompt < 0 or completion < 0:
        raise ValueError("The native reply omitted valid usage")
    details = usage.get("input_token_details") or {}
    ledger.record(sender, Generation(
        call_type=node, model="gpt-5.2", prompt=prompt, completion=completion,
        cached=details.get("cache_read") or 0, cache_write=details.get("cache_creation") or 0,
    ))


async def serve(listener, binding, emit):
    import httpx
    from langchain_openai import OpenAIEmbeddings
    from tiktoken import get_encoding
    import uvicorn

    from langgraph_native.config import load_config
    from langgraph_native.knowledge import KnowledgeIndex
    from langgraph_native.llm import Embeddings
    from langgraph_native.usage import UsageLedger

    from .langchain_lane import create_lane, lane_model
    from .mcp_tools import load_mock_tools

    config = load_config()
    if config.model != "gpt-5.2":
        raise ValueError("Expected the stock agent model")
    ledger = UsageLedger()
    sessions = {}

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=30) as client:
        class RoutedEmbeddings(Embeddings):
            def __init__(self):
                self.model = config.embedding_model
                self._ledger = ledger
                self._encoding = get_encoding("cl100k_base")
                self._client = OpenAIEmbeddings(
                    model=self.model, api_key=binding["retrieval_key"], max_retries=0, timeout=30,
                    base_url=f"http://127.0.0.1:{binding['retrieval_port']}/v1", http_async_client=client,
                )

        with TemporaryDirectory(dir=binding["scratch"]) as directory:
            knowledge = await KnowledgeIndex.build(RoutedEmbeddings(), cache_dir=Path(directory))
        tools = await load_mock_tools(f"http://127.0.0.1:{binding['mcp_port']}/mcp/", binding["mcp_token"])
        model = lane_model(f"http://127.0.0.1:{binding['gateway_port']}/v1", binding["capability"], client)
        app = create_lane(
            model, knowledge, tools, on_usage=lambda *args: record_model_usage(ledger, *args),
            engine_tokens=ledger.payload, on_session=sessions.__setitem__, single_conversation=False,
        )

        class OwnedServer(uvicorn.Server):
            @contextmanager
            def capture_signals(self):
                yield

        server = OwnedServer(uvicorn.Config(
            app, lifespan="on", access_log=False, log_level="warning", timeout_graceful_shutdown=5,
        ))
        task = asyncio.create_task(server.serve(sockets=[listener]))
        try:
            async with asyncio.timeout(8):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("The worker stopped during startup")
                    await asyncio.sleep(0.01)
            emit({"state": "ready", "profile": "langchain"})
            await wait_for_shutdown(task)
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=8)

    if not all(session.closed for session in sessions.values()):
        raise RuntimeError("Native conversation shutdown failed")
    emit({"state": "stopped", "conversations": len(sessions), "shutdown": True})


async def wait_for_shutdown(server_task):
    loop = asyncio.get_running_loop()
    eof = loop.create_future()
    fd = sys.stdin.fileno()

    def ready():
        loop.remove_reader(fd)
        try:
            eof.set_result(os.read(fd, 1))
        except OSError as error:
            eof.set_exception(error)

    loop.add_reader(fd, ready)
    try:
        done, _ = await asyncio.wait({eof, server_task}, return_when=asyncio.FIRST_COMPLETED)
        if server_task in done:
            await server_task
            raise RuntimeError("The worker stopped before launcher shutdown")
        if eof.result():
            raise ValueError("Unexpected worker input")
    finally:
        loop.remove_reader(fd)
        eof.cancel()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listener-fd", type=int, required=True)
    args = parser.parse_args()
    with os.fdopen(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as binding_stream:
        raw = binding_stream.readline(8193)
    if len(raw) > 8192 or not raw.endswith(b"\n"):
        raise ValueError("Expected one bounded launcher binding record")
    binding = decode_binding(raw)
    for package, wanted in (("langchain-core", "1.6.6"), ("langchain-openai", "1.6.7"), ("openai", "2.54.0")):
        if metadata.version(package) != wanted:
            raise ValueError(f"Unexpected SDK version for {package}")
    os.environ.update(LITELLM_LOCAL_MODEL_COST_MAP="True", TIKTOKEN_CACHE_DIR=binding["tokenizer_cache"])
    stdout = sys.stdout

    def emit(record):
        print(json.dumps(record), file=stdout, flush=True)

    with socket.socket(fileno=args.listener_fd) as listener, redirect_stdout(sys.stderr):
        if (listener.family != socket.AF_INET or listener.type != socket.SOCK_STREAM
                or listener.getsockname()[0] != "127.0.0.1" or not listener.getsockname()[1]):
            raise ValueError("Expected an inherited IPv4 loopback listener")
        if listener.getsockname()[1] in {binding["gateway_port"], binding["retrieval_port"], binding["mcp_port"]}:
            raise ValueError("The worker listener must have a distinct port")
        allow_routes(binding)
        asyncio.run(serve(listener, binding, emit))


if __name__ == "__main__":
    main()
