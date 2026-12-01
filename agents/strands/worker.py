"""Supervised Strands worker. All model traffic goes to supplied metered listeners."""

import argparse
import asyncio
from contextlib import contextmanager, redirect_stdout
from importlib import metadata
from pathlib import Path
import json
import os
import re
import socket
import sys

@contextmanager
def listener():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        yield sock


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

PROFILE = "strands"
VERSION = "1.57.1"
STOCK_CONVERSATIONS = 93


def validate_binding(worker, binding, *, stock_suite):
    fields = {"gateway_port", "retrieval_port", "capability", "retrieval_key", "scratch", "tokenizer_cache"}
    if stock_suite:
        fields |= {"mcp_port", "mcp_token"}
    if not isinstance(binding, dict) or set(binding) != fields:
        raise ValueError("Expected the worker's exact route binding")
    ports = [binding["gateway_port"], binding["retrieval_port"]]
    capabilities = [binding["capability"], binding["retrieval_key"]]
    if (any(type(port) is not int or not 0 < port < 65536 for port in ports)
            or len({worker.getsockname()[1], *ports}) != 3):
        raise ValueError("Expected separate worker, agent and retrieval ports")
    if (any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{24,512}", key)
            for key in capabilities) or len(set(capabilities)) != 2):
        raise ValueError("Expected separate opaque capabilities")
    if stock_suite:
        port, token = binding["mcp_port"], binding["mcp_token"]
        if (type(port) is not int or not 0 < port < 65536 or port in {*ports, worker.getsockname()[1]}
                or not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{1,512}", token)
                or token in capabilities):
            raise ValueError("Expected the distinct shared mock MCP route")
    for name in ("scratch", "tokenizer_cache"):
        path = Path(binding[name])
        if not path.is_absolute() or path.resolve() != path or not path.is_dir():
            raise ValueError(f"Expected an owned absolute {name} directory")
    return {("127.0.0.1", port) for port in ports}


async def serve(worker, binding, emit, *, stock_suite=False):
    allowed = validate_binding(worker, binding, stock_suite=stock_suite)
    if metadata.version("strands-agents") != VERSION or metadata.version("openai") != "2.54.0":
        raise ValueError("Expected the pinned Strands and OpenAI SDKs")
    if stock_suite:
        mcp_addr = ("127.0.0.1", binding["mcp_port"])
        deny_other_sockets(allowed | {mcp_addr})
        await serve_local(worker, mcp_addr, binding, emit, stock_suite=True)
        return

    from shared_mcp_server.server import app, authenticated_http_app
    from langgraph_native.config import load_config

    with listener() as mcp_socket:
        mcp_addr = mcp_socket.getsockname()
        deny_other_sockets(allowed | {mcp_addr})
        with control_server(authenticated_http_app(app, load_config().mcp_token)) as mcp:
            task = asyncio.create_task(mcp.serve(sockets=[mcp_socket]))
            try:
                await wait_for_server(mcp, task)
                await serve_local(worker, mcp_addr, binding, emit, stock_suite=False)
            finally:
                mcp.should_exit = True
                await asyncio.wait_for(task, timeout=8)


async def wait_for_shutdown(task):
    loop = asyncio.get_running_loop()
    fd = sys.stdin.fileno()
    eof = loop.create_future()

    def readable():
        loop.remove_reader(fd)
        try:
            eof.set_result(os.read(fd, 1))
        except OSError as error:
            eof.set_exception(error)

    loop.add_reader(fd, readable)
    try:
        done, _ = await asyncio.wait({eof, task}, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            await task
            raise RuntimeError("The worker stopped before launcher shutdown")
        if eof.result():
            raise ValueError("Unexpected worker input")
    finally:
        loop.remove_reader(fd)
        eof.cancel()


async def serve_local(worker, mcp_addr, binding, emit, *, stock_suite):
    from tempfile import TemporaryDirectory

    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"
    from .evaluator_transport import create_app
    from .session import MeteredResponsesModel, StrandsSuite
    from langgraph_native.config import load_config
    from langgraph_native.knowledge import KnowledgeIndex
    from langgraph_native.llm import Embeddings
    from langgraph_native.service import _bill_tools
    from langgraph_native.usage import UsageLedger
    from langchain_openai import OpenAIEmbeddings
    from tiktoken import get_encoding
    import tomllib

    retrieval_url = f'http://127.0.0.1:{binding["retrieval_port"]}/v1'
    os.environ["TIKTOKEN_CACHE_DIR"] = binding["tokenizer_cache"]
    config = load_config()
    config = config.model_copy(update={
        "mcp_server_url": f"http://127.0.0.1:{mcp_addr[1]}/mcp/",
        "mcp_token": binding["mcp_token"] if stock_suite else config.mcp_token,
    })
    settings = tomllib.loads(Path(__file__).with_name("agent.toml").read_text(encoding="utf-8"))
    if (config.model, settings["model"], settings["reasoning_effort"]) != ("gpt-5.2", "gpt-5.2", "none"):
        raise ValueError("The Strands model pin differs from the comparison")
    model = MeteredResponsesModel(
        model_id=settings["model"], stateful=False, use_native_token_count=False,
        params={"reasoning": {"effort": settings["reasoning_effort"]}, "parallel_tool_calls": False},
        client_args={"api_key": binding["capability"],
                     "base_url": f'http://127.0.0.1:{binding["gateway_port"]}/v1',
                     "max_retries": 0, "timeout": 30},
    )
    ledger = UsageLedger()
    class RoutedEmbeddings(Embeddings):
        def __init__(self):
            self.model = config.embedding_model
            self._ledger = ledger
            self._encoding = get_encoding("cl100k_base")
            self._client = OpenAIEmbeddings(model=self.model, base_url=retrieval_url,
                                            api_key=binding["retrieval_key"], max_retries=0)

    sessions = {}
    scratch = Path(binding["scratch"])
    limit = STOCK_CONVERSATIONS if stock_suite else 1
    trace_path = scratch / "strands-native-receipt.json"
    if stock_suite and (trace_path.exists() or trace_path.is_symlink()):
        raise ValueError("Expected a fresh stock worker receipt path")

    def session(sender, observe):
        if len(sessions) >= limit:
            from starlette.exceptions import HTTPException

            raise HTTPException(409, "The Strands job has no remaining conversation identities")
        worker_session = StrandsSuite(sender, model, config, knowledge, tools, ledger, observe)
        sessions[sender] = worker_session
        return worker_session

    with TemporaryDirectory(dir=scratch) as temp:
        knowledge = await KnowledgeIndex.build(RoutedEmbeddings(), cache_dir=Path(temp))
        tools = await _bill_tools(config)
        if "get_current_bill" not in {tool.name for tool in tools}:
            raise RuntimeError("The shared MCP tool catalogue is unavailable")
        app = create_app(PROFILE, session, ledger.payload, single_conversation=not stock_suite)
        with control_server(app) as runtime:
            task = asyncio.create_task(runtime.serve(sockets=[worker]))
            try:
                await wait_for_server(runtime, task)
                emit({"state": "ready", "profile": PROFILE, "sdk": VERSION, "shared_mcp": True,
                      "conversation_limit": limit})
                await wait_for_shutdown(task)
            finally:
                runtime.should_exit = True
                await asyncio.wait_for(task, timeout=8)

    summary = {"state": "stopped", "conversations": len(sessions),
               "shutdown": all(session.closed for session in sessions.values())}
    evidence = {
        "native_calls": {sender: list(session.native_calls.values()) for sender, session in sessions.items()},
        "usage": {sender: ledger.payload(sender) for sender in sessions},
    }
    if stock_suite:
        with trace_path.open("x", encoding="utf-8") as trace:
            json.dump({**summary, **evidence}, trace)
            trace.write("\n")
        emit({**summary, "native_receipt": trace_path.name})
    else:
        emit({**summary, **evidence})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listener-fd", type=int, required=True)
    parser.add_argument("--stock-suite", action="store_true")
    args = parser.parse_args()
    with os.fdopen(sys.stdin.fileno(), "rb", buffering=0, closefd=False) as stream:
        raw = stream.readline(8193)
    if len(raw) > 8192 or not raw.endswith(b"\n"):
        raise ValueError("Expected one bounded launcher binding record")
    binding = json.loads(raw)
    stdout = sys.stdout

    def emit(record):
        print(json.dumps(record), file=stdout, flush=True)

    with socket.socket(fileno=args.listener_fd) as worker, redirect_stdout(sys.stderr):
        if worker.family != socket.AF_INET or worker.type != socket.SOCK_STREAM or worker.getsockname()[0] != "127.0.0.1":
            raise ValueError("Expected an owned IPv4 loopback listener")
        asyncio.run(serve(worker, binding, emit, stock_suite=args.stock_suite))


if __name__ == "__main__":
    main()
