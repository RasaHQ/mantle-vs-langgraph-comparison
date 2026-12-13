"""Serve Deep Agents on an inherited stock evaluator listener."""

import argparse
import asyncio
from contextlib import redirect_stdout
import errno
import json
import os
import re
import socket
import sys
import uuid

from .reference_inputs import reference_scenarios


def validate_binding(binding, listener_port):
    if set(binding) != {"agent", "retrieval", "mcp", "max_conversations"}:
        raise ValueError("Expected an explicit binding for each worker role")
    ports = [listener_port]
    keys = []
    for role in ("agent", "retrieval", "mcp"):
        endpoint = binding[role]
        if set(endpoint) != {"port", "capability"}:
            raise ValueError("Expected a port and capability per role")
        ports.append(endpoint["port"])
        key = endpoint["capability"]
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_.~-]{24,512}", key):
            raise ValueError("Expected an opaque role capability")
        keys.append(key)
    if (any(type(port) is not int or not 1024 <= port <= 65535 for port in ports)
            or len(set(ports)) != len(ports) or len(set(keys)) != len(keys)):
        raise ValueError("Worker and role bindings must be distinct numeric loopback endpoints")
    count = binding["max_conversations"]
    if type(count) is not int or not 1 <= count <= len(reference_scenarios()) * 3:
        raise ValueError("Expected a bounded stock conversation count")
    return {("127.0.0.1", port) for port in ports[1:]}


def restrict_sockets(addresses):
    def guard(event, args):
        if event in {"socket.connect", "socket.sendto"} and args[1] not in addresses:
            raise RuntimeError("Connection outside the owned role routes")
        if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
            raise RuntimeError("Name lookup outside the owned role routes")

    sys.addaudithook(guard)


def check_sender(sender, admitted, limit):
    from starlette.exceptions import HTTPException

    raw = sender.removeprefix("sim-")
    try:
        valid = sender.startswith("sim-") and str(uuid.UUID(raw, version=4)) == raw
    except ValueError:
        valid = False
    if not valid or sender in admitted:
        raise HTTPException(403, "Expected a fresh stock evaluator sender")
    if len(admitted) >= limit:
        raise HTTPException(409, "The job's admitted sender count is exhausted")
    admitted.add(sender)


async def serve(listener, binding, stop, emit):
    restrict_sockets(validate_binding(binding, listener.getsockname()[1]))
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"

    import httpx
    from openai import AsyncOpenAI
    import uvicorn

    from langgraph_native.config import DATA_DIR, load_config
    from langgraph_native.knowledge import KnowledgeIndex, load_chunks
    from langgraph_native.service import _bill_tools
    from langgraph_native.usage import Generation, UsageLedger

    from .evaluator_transport import create_app
    from .session import stock_deepagents_app

    def origin(role):
        return f'http://127.0.0.1:{binding[role]["port"]}'

    def key(role):
        return binding[role]["capability"]

    config = load_config().model_copy(update={
        "mcp_server_url": f"{origin('mcp')}/mcp/", "mcp_token": key("mcp"),
    })
    ledger = UsageLedger()
    admitted = set()
    missing_usage = {}

    def on_model(sender, node, message):
        usage = message.usage_metadata
        if usage is None:
            missing_usage[sender] = missing_usage.get(sender, 0) + 1
            return
        details = usage.get("input_token_details") or {}
        ledger.record(sender, Generation(
            call_type=node, model=config.model, prompt=usage["input_tokens"],
            completion=usage["output_tokens"], cached=details.get("cache_read") or 0,
        ))

    def usage_payload(sender):
        payload = ledger.payload(sender)
        if missing := missing_usage.get(sender):
            payload.update(cost=None, cost_status="partial", missing_model_usage=missing)
        return payload

    class Retrieval:
        async def embed_query(self, sender, text):
            try:
                result = await retrieval.embeddings.create(model=config.embedding_model, input=[text])
            except asyncio.CancelledError:
                # Cancelled with its turn: the provider may still bill it, so cost is partial.
                missing_usage[sender] = missing_usage.get(sender, 0) + 1
                raise
            item, = result.data
            if item.index != 0 or result.usage.prompt_tokens <= 0:
                raise ValueError("Invalid retrieval response or usage")
            ledger.record(sender, Generation(
                call_type="knowledge_embedding", model=config.embedding_model, prompt=result.usage.prompt_tokens,
            ))
            return item.embedding

    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as transport, AsyncOpenAI(
        api_key=key("retrieval"), base_url=f"{origin('retrieval')}/v1",
        max_retries=0, timeout=30, http_client=transport,
    ) as retrieval:
        tools = await _bill_tools(config)
        if not any(tool.name == "get_current_bill" for tool in tools):
            raise RuntimeError("The stock billing MCP catalog is unavailable")
        chunks = load_chunks(DATA_DIR / "references")
        result = await retrieval.embeddings.create(
            model=config.embedding_model, input=[chunk.text for chunk in chunks],
        )
        if [item.index for item in result.data] != list(range(len(chunks))):
            raise ValueError("Retrieval response did not cover the stock knowledge chunks")
        knowledge = KnowledgeIndex(Retrieval(), chunks, [item.embedding for item in result.data])
        async with stock_deepagents_app(
            (f"{origin('agent')}/v1", key("agent")), config=config, knowledge=knowledge, mcp_tools=tools,
            admit=lambda sender: check_sender(sender, admitted, binding["max_conversations"]),
            evaluator_app=create_app, usage_payload=usage_payload, on_model=on_model,
            single_conversation=False,
        ) as app:
            server = uvicorn.Server(uvicorn.Config(
                app, lifespan="on", access_log=False, log_level="warning", timeout_graceful_shutdown=5,
            ))
            task = asyncio.create_task(server.serve(sockets=[listener]))
            try:
                async with asyncio.timeout(15):
                    while not server.started:
                        if task.done():
                            await task
                            raise RuntimeError("Deep Agents listener failed to start")
                        await asyncio.sleep(0.01)
                emit({"state": "ready", "profile": "deepagents"})
                await stop()
            finally:
                server.should_exit = True
                await asyncio.wait_for(task, timeout=10)
    # Every admitted conversation's usage, including one that failed or was cancelled:
    # the stock evaluator fetches engine_tokens only for conversations that finish.
    emit({"state": "stopped", "conversations": len(admitted),
          "usage": {sender: usage_payload(sender) for sender in sorted(admitted)}})


def is_listening(listener):
    if listener.family != socket.AF_INET or listener.type != socket.SOCK_STREAM:
        return False
    address = listener.getsockname()
    if address[0] != "127.0.0.1" or not address[1]:
        return False
    try:
        return bool(listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN))
    except OSError as error:
        if sys.platform != "darwin" or error.errno != errno.ENOPROTOOPT:
            raise
    # Darwin may omit SO_ACCEPTCONN. A TCP handshake confirms the inherited
    # socket is listening before the worker can initialize any model client.
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(address) == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listener-fd", type=int, required=True)
    args = parser.parse_args()
    raw = sys.stdin.buffer.readline(8192)
    if not raw.endswith(b"\n"):
        parser.error("Expected one bounded role-binding line")
    binding = json.loads(raw)
    stdout = sys.stdout

    def emit(record):
        print(json.dumps(record), file=stdout, flush=True)

    async def stop():
        if await asyncio.to_thread(sys.stdin.buffer.read, 1):
            raise ValueError("Unexpected additional worker input")

    with socket.socket(fileno=args.listener_fd) as listener, redirect_stdout(sys.stderr):
        if not is_listening(listener):
            raise ValueError("Expected an inherited IPv4 loopback listener")
        asyncio.run(serve(listener, binding, stop, emit))


if __name__ == "__main__":
    main()
