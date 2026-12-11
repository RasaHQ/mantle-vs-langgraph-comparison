"""Bind the stock mock MCP service's published tools to Plain LangChain."""

from contextlib import asynccontextmanager
import json
from urllib.parse import urlsplit

import httpx
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


class MockTool(StructuredTool):
    async def ainvoke(self, tool_call, config=None, **kwargs):
        callback = await super().ainvoke(tool_call, config, **kwargs)
        if not isinstance(callback, ToolMessage) or callback.tool_call_id != tool_call["id"]:
            raise ValueError("MCP tool returned an unexpected LangChain callback")
        return callback.model_copy(update={"status": "error" if callback.artifact else "success"})


async def load_mock_tools(url, capability):
    origin = urlsplit(url)
    if (origin.scheme != "http" or origin.hostname != "127.0.0.1" or not origin.port
            or origin.path != "/mcp/" or origin.username or origin.password
            or origin.query or origin.fragment or not capability):
        raise ValueError("Expected the lane-owned authenticated mock MCP origin")

    @asynccontextmanager
    async def connection():
        async with httpx.AsyncClient(
            headers={"Authorization": f"Bearer {capability}"}, timeout=30,
            follow_redirects=False, trust_env=False,
        ) as client, streamable_http_client(url, http_client=client) as streams:
            async with ClientSession(*streams[:2]) as session:
                await session.initialize()
                yield session

    async with connection() as session:
        page = await session.list_tools()
        if page.nextCursor or not page.tools:
            raise ValueError("Unexpected stock mock MCP tool listing")

    def bind(spec):
        async def invoke(**arguments):
            async with connection() as session:
                result = await session.call_tool(spec.name, arguments)
            content = result.structuredContent
            if content is None:
                content = [item.model_dump(mode="json", by_alias=True) for item in result.content]
            return json.dumps(content, ensure_ascii=False), result.isError

        return MockTool.from_function(
            coroutine=invoke, name=spec.name, description=spec.description,
            args_schema=spec.inputSchema, response_format="content_and_artifact",
        )

    return [bind(spec) for spec in page.tools]
