import os
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(override=True)

# The parent already runs in the project environment, including under uv run.
def python_server(script: str):
    return {"command": sys.executable, "args": [str(Path(__file__).with_name(script))]}


def external_server(command: str, local_command: str, *args: str):
    if os.getenv("MCP_PREINSTALLED") == "1":
        return {"command": command, "args": []}
    return {"command": local_command, "args": list(args)}


trader_mcp_server_params = [
    python_server("accounts_server.py"),
    python_server("market_server.py"),
]

# The full set of MCP servers for the researcher: Fetch, SearXNG and Memory


def researcher_mcp_server_params(name: str):
    return [
        external_server("mcp-server-fetch", "uvx", "mcp-server-fetch"),
        {
            **external_server("mcp-memory-libsql", "npx", "-y", "mcp-memory-libsql"),
            "env": {"LIBSQL_URL": f"file:./memory/{name}.db"},
        },
        {
            **python_server("search_server.py"),
            "env": {"SEARXNG_URL": os.getenv("SEARXNG_URL") or "http://127.0.0.1:8888"},
        },
        # Disabled Tavily alternative. Restore this block in place of search_server.py.
        # {
        #     **external_server("tavily-mcp", "npx", "-y", "tavily-mcp@latest"),
        #     "env": {"TAVILY_API_KEY": os.getenv("TAVILY_API_KEY") or ""},
        # },
    ]
