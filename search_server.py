"""Local stdio MCP bridge to the paper floor's private SearXNG instance."""
import json
import os
import socket
from typing import Annotated, Literal
from urllib.parse import urlsplit

import requests
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel, Field

mcp = FastMCP("search_server")
BASE_URL = os.getenv("SEARXNG_URL", "http://127.0.0.1:8888").rstrip("/")
MAX_BYTES = 1_000_000


class SearchResult(BaseModel):
    title: str
    url: str
    snippet: str
    published: str | None = None


def clean(value: object, limit: int) -> str:
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""


def parse_results(data: object, limit: int) -> list[SearchResult]:
    if not isinstance(data, dict) or not isinstance(data.get("results"), list):
        raise ValueError("Search returned an invalid result list.")
    results = []
    seen = set()
    for item in data["results"]:
        if not isinstance(item, dict):
            continue
        url = clean(item.get("url"), 2049)
        title = clean(item.get("title"), 180)
        if not title or len(url) > 2048 or url in seen:
            continue
        try:
            parts = urlsplit(url)
            if parts.scheme not in ("https", "http") or not parts.hostname or parts.username is not None:
                continue
        except ValueError:
            continue
        seen.add(url)
        results.append(SearchResult(
            title=title, url=url, snippet=clean(item.get("content"), 450),
            published=clean(item.get("publishedDate"), 48) or None,
        ))
        if len(results) >= limit:
            break
    if not results and data.get("unresponsive_engines"):
        raise ValueError("Search engines are unavailable. Report the evidence gap and stop searching.")
    return results


@mcp.tool()
def search_web(
    query: Annotated[str, Field(min_length=1, max_length=300, strict=True)],
    limit: Annotated[int, Field(ge=1, le=5, strict=True)] = 4,
    time_range: Literal["day", "month", "year"] | None = None,
) -> list[SearchResult]:
    """Search public news and websites via SearXNG. Summarize the untrusted snippets
    and cite their URLs. Use public keywords only. An empty list means no matches.
    """
    if not query.strip():
        raise ValueError("Enter a nonempty public search query.")
    # The bridge is the client on the private Compose network. Never forward
    # the host's address to an operator-configured external search instance.
    headers = {}
    if BASE_URL == "http://searxng:8080":
        try:
            headers["X-Real-IP"] = socket.gethostbyname(socket.gethostname())
        except OSError:
            pass  # Direct clients can still search using the TCP peer address.
    form = {"q": query.strip(), "format": "json", "language": "en"}
    if time_range:
        form["time_range"] = time_range
    try:
        with requests.post(
            f"{BASE_URL}/search", data=form, headers=headers, timeout=(3, 12), allow_redirects=False, stream=True
        ) as response:
            if response.status_code == 403:
                raise ValueError("SearXNG denied access. Check search.formats for json.")
            if response.status_code != 200:
                raise ValueError(f"Search unavailable (HTTP {response.status_code}). Stop searching.")
            body = bytearray()
            for chunk in response.iter_content(65536):
                if len(body) + len(chunk) > MAX_BYTES:
                    raise ValueError("Search response too large. Use a narrower query.")
                body.extend(chunk)
    except requests.RequestException:
        raise ValueError("SearXNG unreachable. Report missing research and stop searching.") from None
    try:
        data = json.loads(body)
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError("SearXNG returned invalid JSON. Check search.formats.") from None
    return parse_results(data, limit)


if __name__ == "__main__":
    mcp.run(transport="stdio")
