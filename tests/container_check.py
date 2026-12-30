"""Offline tool discovery inside a disposable image. See DOCKER.md."""
import asyncio
import os
import sys
from pathlib import Path

import mcp
from mcp.client.stdio import stdio_client
from mcp_params import researcher_mcp_server_params, trader_mcp_server_params
from accounts_client import read_accounts_resource

async def main():
    assert not Path("/app/.env").exists()
    assert os.getuid() != 0
    assert os.getenv("TAVILY_API_KEY") == "fixture"
    await read_accounts_resource("fixture")
    for params in trader_mcp_server_params + researcher_mcp_server_params("fixture"):
        async with asyncio.timeout(30):
            async with stdio_client(mcp.StdioServerParameters(**params)) as streams:
                async with mcp.ClientSession(*streams) as session:
                    await session.initialize()
                    tools = (await session.list_tools()).tools
                    assert tools
                    print(params["command"], len(tools))
    print("Local MCP smoke passed")

asyncio.run(main())
