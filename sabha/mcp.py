"""Attach allowlisted tools from an administrator-configured MCP server."""

import asyncio

from sabha.agent import Tool


class McpConnector:
    def __init__(self, url, allowed):
        self.url = url
        self.allowed = set(allowed)

    async def _request(self, name=None, arguments=None):
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client

        async with streamable_http_client(self.url) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                if name is not None:
                    result = await session.call_tool(name, arguments)
                    return result.model_dump(mode="json")
                cursor = None
                tools = []
                while True:
                    page = await session.list_tools(cursor=cursor)
                    tools.extend(page.tools)
                    cursor = page.nextCursor
                    if not cursor:
                        return tools

    def _handler(self, name):
        def call(_, **arguments):
            async def invoke():
                return await asyncio.wait_for(self._request(name, arguments), timeout=20)
            return asyncio.run(invoke())
        return call

    def tools(self):
        async def discover():
            return await asyncio.wait_for(self._request(), timeout=20)
        return [
            Tool(tool.name, tool.description or tool.name, tool.inputSchema,
                 self._handler(tool.name))
            for tool in asyncio.run(discover()) if tool.name in self.allowed
        ]
