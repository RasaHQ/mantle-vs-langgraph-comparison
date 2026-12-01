"""Serve isolated Pipecat conversations through Runtime-owned loopback routes."""

import argparse
import asyncio
from importlib.metadata import version
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit


def route(binding, path):
    parsed = urlsplit(binding["url"])
    key = binding["capability"]
    if (parsed.scheme != "http" or not parsed.port
            or parsed.netloc != f"127.0.0.1:{parsed.port}"
            or parsed.path != path or parsed.query or parsed.fragment
            or not isinstance(key, str) or len(key) < 24):
        raise ValueError("Expected a capability for an exact loopback route")
    return binding["url"], key


async def serve(port, binding):
    if version("pipecat-ai") != "1.12.0" or version("openai") != "2.54.0":
        raise ValueError("Expected the pinned Pipecat worker runtime")
    if set(binding) != {"agent", "retrieval", "mcp"}:
        raise ValueError("Expected the owner's admitted agent, retrieval and MCP bindings")
    agent_url, agent_key = route(binding["agent"], "/v1")
    retrieval_url, retrieval_key = route(binding["retrieval"], "/v1")
    mcp_url, mcp_key = route(binding["mcp"], "/mcp/")
    if len({agent_key, retrieval_key, mcp_key}) != 3:
        raise ValueError("Expected independent role capabilities")

    allowed = {("127.0.0.1", urlsplit(url).port) for url in (agent_url, retrieval_url, mcp_url)}

    def restrict_connections(event, args):
        if event in {"socket.connect", "socket.sendto"} and args[1] not in allowed:
            raise RuntimeError("Connection outside the owned role routes")
        if event == "socket.getaddrinfo" and args[0] != "127.0.0.1":
            raise RuntimeError("Name lookup outside the owned role routes")

    sys.addaudithook(restrict_connections)
    os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] = "True"

    import httpx
    from loguru import logger
    from openai import AsyncOpenAI
    import uvicorn

    from langgraph_native.config import DATA_DIR, load_config
    from langgraph_native.knowledge import KnowledgeIndex, load_chunks
    from langgraph_native.service import _bill_tools
    from langgraph_native.usage import Generation, UsageLedger
    from .worker import create_pipecat_app

    config = load_config().model_copy(update={"mcp_server_url": mcp_url, "mcp_token": mcp_key})
    ledger = UsageLedger()
    sessions = []
    # The admitted job has 93 attempts. The stock evaluator schedules at most
    # 15 concurrently. The shared gateway owns provider-side spend admission.
    def admit(sender):
        if len(sessions) >= 93:
            raise ValueError("The admitted suite's sender count was exhausted")

    class Embeddings:
        async def embed_query(self, sender, text):
            response = await retrieval.embeddings.create(model=config.embedding_model, input=[text])
            item, = response.data
            if item.index != 0 or response.usage.prompt_tokens <= 0:
                raise ValueError("Invalid retrieval response usage or index")
            ledger.record(sender, Generation(
                call_type="knowledge_embedding", model=config.embedding_model,
                prompt=response.usage.prompt_tokens,
            ))
            return item.embedding

    logger.remove()
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False) as http:
        async with (
            AsyncOpenAI(api_key=agent_key, base_url=agent_url, max_retries=0,
                        timeout=30, http_client=http) as agent,
            AsyncOpenAI(api_key=retrieval_key, base_url=retrieval_url, max_retries=0,
                        timeout=30, http_client=http) as retrieval,
        ):
            tools = await _bill_tools(config)
            if not any(tool.name == "get_current_bill" for tool in tools):
                raise ValueError("The stock billing MCP tool was unavailable")
            chunks = load_chunks(DATA_DIR / "references")
            response = await retrieval.embeddings.create(
                model=config.embedding_model, input=[chunk.text for chunk in chunks],
            )
            if [row.index for row in response.data] != list(range(len(chunks))):
                raise ValueError("Retrieval index response did not cover the stock chunks")
            knowledge = KnowledgeIndex(Embeddings(), chunks, [row.embedding for row in response.data])
            app = create_pipecat_app(
                client=agent, capability=agent_key, config=config, knowledge=knowledge, mcp_tools=tools,
                ledger=ledger, sessions=sessions, admit=admit, single_conversation=False,
            )
            await uvicorn.Server(uvicorn.Config(
                app, host="127.0.0.1", port=port, access_log=False, timeout_graceful_shutdown=5,
            )).serve()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--binding", type=Path, required=True)
    args = parser.parse_args()
    path = args.binding
    if (not 1024 <= args.port < 65536 or not path.is_absolute()
            or path.resolve() != path or not path.is_file() or path.stat().st_mode & 0o077
            or path.stat().st_uid != os.getuid()):
        parser.error("Expected an owned port and an absolute private Runtime binding file")
    asyncio.run(serve(args.port, json.loads(path.read_bytes())))


if __name__ == "__main__":
    main()
