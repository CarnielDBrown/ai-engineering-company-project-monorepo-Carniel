"""LangChain MCP adapter client for the HealthCore MCP server."""

from __future__ import annotations

import asyncio
import os

from langchain_mcp_adapters.client import MultiServerMCPClient


def _mcp_config() -> dict:
    url = os.getenv("HEALTHCORE_MCP_URL", "http://127.0.0.1:8001/mcp").strip()
    token = os.getenv("MCP_ACCESS_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return {
        "healthcore": {
            "transport": "streamable_http",
            "url": url,
            "headers": headers,
        }
    }


async def get_mcp_tools_async():
    client = MultiServerMCPClient(connections=_mcp_config())
    return await client.get_tools()


async def call_mcp_tool_async(name: str, arguments: dict):
    client = MultiServerMCPClient(connections=_mcp_config())
    tools = await client.get_tools()
    for tool in tools:
        if tool.name == name:
            return await tool.ainvoke(arguments)
    raise LookupError(f"MCP tool not found: {name}")


def call_mcp_tool(name: str, arguments: dict):
    return asyncio.run(call_mcp_tool_async(name, arguments))
