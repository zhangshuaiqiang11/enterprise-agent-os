"""Public-only search: fixed destinations, bounded inputs/results, no tenant/history/token egress."""
import asyncio
import html
import re
from urllib.parse import quote

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

EXA_URL = "https://mcp.exa.ai/mcp?tools=web_search_exa"
SEARCH_TOOLS = {
    "public_web_search": "web",
    "public_repository_search": "github",
    "public_encyclopedia_search": "wiki",
}
_PREFIX = re.compile(r"^(?:请|帮我|请帮我)?\s*(公开搜索|网上搜索|联网搜索|上网搜索|在网上搜一下|在网上查一下|网上搜一下|网上查一下|搜索开源项目|搜索百科)\s*[：:]?\s*(.*?)\s*$", re.S)
_PRIVATE = re.compile(
    r"(?i)(?:review-|quote-|PAY-\d|sk-[a-z0-9]|bearer\s|api[_ -]?key|password|密码|密钥|令牌|身份证|内部成本|客户名单|私有记忆|内部文件|本公司|公司内部|审批单|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:\d[ -]?){11,})"
)


def search_slots(text: str) -> dict | None:
    match = _PREFIX.fullmatch(text.strip())
    if not match:
        return None
    provider = {"搜索开源项目": "github", "搜索百科": "wiki"}.get(match[1], "web")
    tool = next(name for name, value in SEARCH_TOOLS.items() if value == provider)
    return {"query": match[2], "tool": tool}


def validate_query(query: str) -> str:
    query = query.strip()
    if not 1 <= len(query) <= 300 or "\n" in query or _PRIVATE.search(query):
        raise ValueError("仅允许不含内部编号、凭据、个人信息的单行公开搜索词")
    return query


def _plain(value, limit=350):
    clean = re.sub(r"<[^>]*>", "", str(value or ""))
    return html.unescape(clean).replace("\n", " ").strip()[:limit]


async def _public_get(http, url, params):
    # Only idempotent public reads, limited retry on connection failure.
    for attempt in range(2):
        try:
            return await http.get(url, params=params, timeout=httpx.Timeout(10, connect=5))
        except (httpx.ConnectTimeout, httpx.ConnectError):
            if attempt:
                raise
            await asyncio.sleep(0.3)


async def search_public(tool: str, query: str) -> dict:
    query = validate_query(query)
    if tool not in SEARCH_TOOLS:
        raise ValueError("Unknown search tool")
    provider = SEARCH_TOOLS[tool]
    # No Authorization header, session identity, conversation context, or custom URLs.
    async with asyncio.timeout(25):
        async with httpx.AsyncClient(timeout=12, follow_redirects=False, headers={
            "User-Agent": "EnterpriseAgentOS/1.0 (public-research)"
        }) as http:
            if provider == "github":
                response = await _public_get(http, "https://api.github.com/search/repositories",
                    params={"q": query, "per_page": 5})
                response.raise_for_status()
                return {"provider": "GitHub API", "results": [
                    {"title": _plain(item["full_name"], 180), "url": item["html_url"],
                     "summary": _plain(item.get("description"))}
                    for item in response.json().get("items", [])[:5]
                    if item.get("private") is False and str(item.get("html_url", "")).startswith("https://github.com/")
                ]}
            if provider == "wiki":
                lang = "zh" if re.search(r"[\u4e00-\u9fff]", query) else "en"
                response = await _public_get(http, f"https://{lang}.wikipedia.org/w/api.php",
                    params={"action": "query", "list": "search", "srsearch": query, "format": "json", "srlimit": 5})
                response.raise_for_status()
                return {"provider": "Wikipedia API", "results": [
                    {"title": _plain(item["title"], 180),
                     "url": f"https://{lang}.wikipedia.org/wiki/" + quote(item["title"].replace(" ", "_"), safe=""),
                     "summary": _plain(item.get("snippet"))}
                    for item in response.json().get("query", {}).get("search", [])[:5]
                ]}
            # Actual third-party MCP handshake, discovery, allowlisted tool invocation.
            async with streamable_http_client(EXA_URL, http_client=http) as (read, write, _):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    tools = await session.list_tools()
                    if not any(t.name == "web_search_exa" for t in tools.tools):
                        raise RuntimeError("Exa tool not advertised")
                    result = await session.call_tool("web_search_exa", {
                        "query": query, "numResults": 5,
                        "objective": "Find relevant authoritative public sources with titles and URLs. Extract only factual excerpts."
                    })
                    if result.isError:
                        raise RuntimeError("Exa search failed")
                    blocks = [b.text for b in result.content if getattr(b, "type", None) == "text"]
                    if not blocks:
                        raise RuntimeError("Exa returned no text")
                    return {"provider": "Exa MCP", "excerpt": "\n".join(blocks)[:6000]}
