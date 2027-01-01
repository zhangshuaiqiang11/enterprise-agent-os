"""Public-only search: fixed destinations, bounded inputs/results, no tenant/history/token egress."""
import asyncio
import html
import os
import re
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote, urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from packages.tooling.public_search_intent import TIME_REFERENCE, search_slots, validate_query

EXA_URL = "https://mcp.exa.ai/mcp?tools=web_search_exa"
SEARCH_TOOLS = {
    "public_web_search": "web",
    "public_repository_search": "github",
    "public_encyclopedia_search": "wiki",
}


class PublicSearchRateLimited(RuntimeError):
    """The external search tool could not service this request within its quota."""


def user_timezone(value: str | None = None) -> ZoneInfo:
    try:
        return ZoneInfo(value or os.getenv("AGENT_CHAT_DEFAULT_TIME_ZONE", "Asia/Shanghai"))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("时区须使用有效的 IANA 名称，例如 Asia/Shanghai") from exc


def _day_count(text: str) -> int:
    if text.isascii():
        return int(text)
    digits = "零一二三四五六七八九"
    head, tens, tail = text.replace("两", "二").partition("十")
    if not tens:
        return digits.index(head)
    return 10 * digits.index(head or "一") + digits.index(tail or "零")


def resolve_search_window(query: str, zone: ZoneInfo, now: datetime | None = None) -> tuple[date, date] | None:
    local_day = (now or datetime.now(UTC)).astimezone(zone).date()
    yesterday = local_day - timedelta(days=1)
    monday = local_day - timedelta(days=local_day.weekday())
    fixed = {"today": (local_day, local_day), "yesterday": (yesterday, yesterday),
             "this_week": (monday, local_day), "last_week": (monday - timedelta(days=7), monday - timedelta(days=1)),
             "two_days": (yesterday, local_day), "recent": (local_day - timedelta(days=6), local_day),
             "month": (local_day - timedelta(days=29), local_day)}
    windows = set()
    for match in TIME_REFERENCE.finditer(query):
        if match.lastgroup == "days":
            count = _day_count(match["count"])
            if not 1 <= count <= 30:
                raise ValueError("请将公开新闻检索范围限定在 1 至 30 天")
            windows.add((local_day - timedelta(days=count - 1), local_day))
        else:
            windows.add(fixed[match.lastgroup])
    if len(windows) > 1:
        raise ValueError("请一次指定一个新闻发布时间范围")
    return windows.pop() if windows else None


def resolve_search_day(query: str, zone: ZoneInfo, now: datetime | None = None) -> date | None:
    window = resolve_search_window(query, zone, now)
    return window[1] if window and window[0] == window[1] else None


def verified_publication(item: dict, day: date, zone: ZoneInfo, now: datetime, *, start: date | None = None) -> dict | None:
    try:
        title, url = item["title"], item["url"]
        if not isinstance(title, str) or not isinstance(url, str):
            return None
        parts = urlsplit(url)
        published = datetime.fromisoformat(item["published_at"])
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or re.search(r"[\s<>\[\]()\\`\"\x00-\x1f]", url) or published.utcoffset() is None
                or not (start or day) <= published.astimezone(zone).date() <= day or published > now):
            return None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    result = {"title": _plain(title, 180), "url": url,
              "published_at": published.astimezone(zone).isoformat(timespec="seconds")}
    if isinstance(item.get("excerpt"), str) and (excerpt := _plain(item["excerpt"], 350)):
        result["excerpt"] = excerpt
    return result


def dated_results(blocks: list[str], day: date, zone: ZoneInfo, now: datetime, *, start: date | None = None) -> list[dict]:
    results = {}
    for block in blocks:
        # Exa MCP returns text records. Read the leading metadata fields only.
        records = re.split(r"(?m)^Title:[ \t]*", block)
        for record in records[1:]:
            header = re.match(r"([^\r\n]+)\r?\nURL:[ \t]*(\S+)[ \t]*\r?\nPublished:[ \t]*(\S+)", record)
            if not header:
                continue
            title, url, timestamp = header.groups()
            item = verified_publication({"title": title, "url": url, "published_at": timestamp}, day, zone, now, start=start)
            if item:
                # Exa may include source text after the metadata. Keep a bounded
                # excerpt as data for case research, when the provider supplies it.
                if excerpt := re.search(r"(?ms)^(?:Text|Highlights):[ \t]*(.+?)(?=\n[A-Za-z][A-Za-z ]{0,24}:|\Z)", record):
                    if clean := _plain(excerpt[1], 350):
                        item["excerpt"] = clean
                results.setdefault(url, item)
    return sorted(results.values(), key=lambda item: datetime.fromisoformat(item["published_at"]), reverse=True)[:5]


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


async def search_public(tool: str, query: str, *, publication_date: date | None = None,
                        publication_start_date: date | None = None, time_zone: str | None = None) -> dict:
    query = validate_query(query)
    if tool not in SEARCH_TOOLS:
        raise ValueError("Unknown search tool")
    provider = SEARCH_TOOLS[tool]
    zone = user_timezone(time_zone) if publication_date else None
    objective = "Find relevant authoritative public sources with titles and URLs. Extract only factual excerpts."
    start = publication_start_date or publication_date
    if publication_date:
        if not 0 <= (publication_date - start).days < 30:
            raise ValueError("Invalid publication window")
        period = publication_date.isoformat() if start == publication_date else f"{start} 至 {publication_date}"
        query = TIME_REFERENCE.sub(period, query)
        objective = (f"Find original news reports published from {start} through {publication_date}, inclusive, in {zone.key}. "
                     "Exclude other dates. Preserve each result's Title, URL and Published timestamp with its UTC offset or Z.")
        if any(word in query for word in ("案例", "落地", "实践")):
            objective = (f"Find documented public case studies and reports published from {start} through {publication_date}, "
                         f"inclusive, in {zone.key}. Prefer primary sources describing the organization, implementation "
                         "and measured outcomes. Preserve Title, URL, Published with UTC offset or Z, and source Text.")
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
                        "query": query, "numResults": 10 if publication_date else 5,
                        "objective": objective,
                    })
                    blocks = [b.text for b in result.content if getattr(b, "type", None) == "text"]
                    if result.isError:
                        if any(re.search(r"\b(?:429|too many requests|rate.limit|quota exceeded)\b", block[:500], re.I) for block in blocks):
                            raise PublicSearchRateLimited()
                        raise RuntimeError("Exa search failed")
                    if not blocks:
                        raise RuntimeError("Exa returned no text")
                    if publication_date:
                        return {"provider": "Exa MCP", "publication_date": publication_date.isoformat(),
                                "time_zone": zone.key, "results": dated_results(blocks, publication_date, zone, datetime.now(UTC), start=start),
                                **({"publication_start_date": start.isoformat()} if publication_start_date else {})}
                    return {"provider": "Exa MCP", "excerpt": "\n".join(blocks)[:6000]}
