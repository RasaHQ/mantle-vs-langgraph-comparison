"""Supervised LiveKit worker. All model traffic goes to supplied metered listeners."""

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

def deny_other_sockets(addresses):
    def audit(event, args):
        if event in {"socket.connect", "socket.sendto"} and args[1] not in addresses:
            raise RuntimeError("Socket activity outside the admitted loopback listeners")
        if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
            raise RuntimeError("Name lookup outside the admitted loopback listeners")

    sys.addaudithook(audit)


@contextmanager
def control_server(app):
    import uvicorn

    class Server(uvicorn.Server):
        @contextmanager
        def capture_signals(self):
            yield

    server = Server(uvicorn.Config(app, lifespan="on", access_log=False,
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
                raise RuntimeError("A loopback listener did not start")
            await asyncio.sleep(0.01)

PROFILE = "livekit"
VERSIONS = {"livekit": "1.1.20", "livekit-agents": "1.8.4",
            "livekit-plugins-openai": "1.8.4", "openai": "2.54.0"}


async def serve(worker, binding, emit):
    ports = (binding["gateway_port"], binding["retrieval_port"], binding["mcp_port"])
    capabilities = (binding["capability"], binding["retrieval_key"], binding["mcp_token"])
    if len(set(ports)) != 3 or any(type(port) is not int or not 0 < port < 65536 for port in ports):
        raise ValueError("Expected separate agent, retrieval and MCP ports")
    if len(set(capabilities)) != 3 or any(
        not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{24,512}", key)
        for key in capabilities
    ):
        raise ValueError("Expected separate opaque gateway capabilities")
    if any(metadata.version(package) != version for package, version in VERSIONS.items()):
        raise ValueError("Expected the pinned LiveKit and OpenAI SDKs")
    if worker.getsockname()[1] in ports:
        raise ValueError("The worker listener must have a distinct port")
    deny_other_sockets({("127.0.0.1", port) for port in ports})
    await serve_local(worker, binding, emit)


def owned_directory(value):
    path = Path(value)
    if not path.is_absolute() or path.resolve() != path or not path.is_dir():
        raise ValueError("Expected an owned absolute directory")
    return path


async def serve_local(worker, binding, emit):
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    os.environ["TIKTOKEN_CACHE_DIR"] = str(owned_directory(binding["tokenizer_cache"]))
    from langchain_openai import OpenAIEmbeddings
    from langgraph_native.config import load_config
    from langgraph_native.knowledge import KnowledgeIndex
    from langgraph_native.llm import Embeddings
    from langgraph_native.service import _bill_tools
    from langgraph_native.usage import Generation, UsageLedger
    from tiktoken import get_encoding

    from .evaluator_transport import create_app
    from .session import MODEL, REASONING_EFFORT
    from .worker import stock_livekit_app

    config = load_config().model_copy(update={
        "mcp_server_url": f'http://127.0.0.1:{binding["mcp_port"]}/mcp/',
        "mcp_token": binding["mcp_token"],
    })
    if (config.model, MODEL, REASONING_EFFORT) != ("gpt-5.2", "gpt-5.2", "none"):
        raise ValueError("The LiveKit model pin differs from the benchmark")
    ledger = UsageLedger()

    class RoutedEmbeddings(Embeddings):
        def __init__(self):
            self.model = config.embedding_model
            self._ledger = ledger
            self._encoding = get_encoding("cl100k_base")
            self._client = OpenAIEmbeddings(
                model=self.model, base_url=f'http://127.0.0.1:{binding["retrieval_port"]}/v1',
                api_key=binding["retrieval_key"], max_retries=0,
            )

    sender_ids = []
    usage_incomplete = set()

    max_senders = binding.get("max_conversations", 93)
    if type(max_senders) is not int or not 1 <= max_senders <= 93:
        raise ValueError("Expected a stock suite conversation count")

    def admit(sender):
        if len(sender_ids) >= max_senders:
            raise ValueError("The admitted suite's sender count was exhausted")
        sender_ids.append(sender)

    def record(sender, row):
        if row.cancelled or not row.request_id or row.total_tokens <= 0:
            usage_incomplete.add(sender)
            return
        ledger.record(sender, Generation(
            call_type="livekit_responses", model=MODEL, prompt=row.prompt_tokens,
            completion=row.completion_tokens, cached=row.prompt_cached_tokens,
            cache_write=row.cache_creation_tokens,
        ))

    def usage(sender):
        payload = ledger.payload(sender)
        if sender in usage_incomplete:
            return {**payload, "status": "partial", "cost_status": "partial"}
        return payload

    gateway = (f'http://127.0.0.1:{binding["gateway_port"]}/v1', binding["capability"])
    scratch = owned_directory(binding["scratch"])
    with TemporaryDirectory(dir=scratch) as temp:
        knowledge = await KnowledgeIndex.build(RoutedEmbeddings(), cache_dir=Path(temp))
    tools = await _bill_tools(config)
    if "get_current_bill" not in {tool.name for tool in tools}:
        raise RuntimeError("The shared MCP tool catalogue is unavailable")
    async with stock_livekit_app(
        gateway, config=config, knowledge=knowledge, mcp_tools=tools, admit=admit,
        evaluator_app=create_app, usage_payload=usage, on_usage=record,
        single_conversation=False,
    ) as evaluator_app:
        with control_server(evaluator_app) as runtime:
            runtime_task = asyncio.create_task(runtime.serve(sockets=[worker]))
            try:
                await wait_for_server(runtime, runtime_task)
                emit({"state": "ready", "profile": PROFILE, "sdk": VERSIONS["livekit-agents"],
                      "shared_mcp": True})
                await wait_for_shutdown(runtime_task)
            finally:
                runtime.should_exit = True
                await asyncio.wait_for(runtime_task, timeout=8)
    emit({"state": "stopped", "conversations": len(sender_ids), "shutdown": True,
          "usage": {sender: usage(sender) for sender in sender_ids}})


async def wait_for_shutdown(server_task):
    loop = asyncio.get_running_loop()
    fd = sys.stdin.fileno()
    eof = loop.create_future()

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
    binding = json.loads(raw)
    stdout = sys.stdout

    def emit(record):
        print(json.dumps(record), file=stdout, flush=True)

    with socket.socket(fileno=args.listener_fd) as worker, redirect_stdout(sys.stderr):
        if (worker.family != socket.AF_INET or worker.type != socket.SOCK_STREAM
                or worker.getsockname()[0] != "127.0.0.1" or not worker.getsockname()[1]):
            raise ValueError("Expected an inherited IPv4 loopback listener")
        worker.listen()
        asyncio.run(serve(worker, binding, emit))


if __name__ == "__main__":
    main()
