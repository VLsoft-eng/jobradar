"""Web tools (ticket B1): search + page fetch.

Transport functions are injectable so tests and offline dev run without
network; production uses Tavily Search API (key in env TAVILY_API_KEY).
"""
from __future__ import annotations

import json
import urllib.request
from html.parser import HTMLParser
from typing import Any, Callable, Dict, Optional

TAVILY_SEARCH_URL = "https://api.tavily.com/search"
DEFAULT_USER_AGENT = "JobRadar-Agent/0.1 (+https://github.com/VLsoft-eng/jobradar)"

#: POST JSON -> parsed JSON
JsonTransport = Callable[..., Dict[str, Any]]
#: GET url -> text
GetTransport = Callable[..., str]


def _http_json(url: str, payload: Dict[str, Any], *, api_key: Optional[str] = None, timeout_s: float = 15.0) -> Dict[str, Any]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    request = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST"
    )
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        return json.loads(response.read().decode("utf-8"))


def _http_get(url: str, *, timeout_s: float = 20.0, **_ignored) -> str:
    request = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
    with urllib.request.urlopen(request, timeout=timeout_s) as response:
        return response.read().decode("utf-8", errors="replace")


class _TextExtractor(HTMLParser):
    """Crude but dependency-free HTML -> text (drops script/style/tags)."""

    _SKIP = {"script", "style", "noscript", "svg", "head"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._chunks: list = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1

    def handle_data(self, data):
        if not self._skip_depth:
            collapsed = " ".join(data.split())
            if collapsed:
                self._chunks.append(collapsed)

    def text(self) -> str:
        return "\n".join(self._chunks)


def html_to_text(html: str) -> str:
    extractor = _TextExtractor()
    try:
        extractor.feed(html)
    except Exception:  # noqa: BLE001 - broken html still returns something
        return html
    return extractor.text()


def web_search(
    query: str,
    *,
    api_key: Optional[str],
    max_results: int = 5,
    transport: Optional[JsonTransport] = None,
    timeout_s: float = 15.0,
) -> str:
    """Tavily search; returns numbered results with source links."""
    if not api_key:
        return "Error: web search is not configured (set TAVILY_API_KEY)"
    post = transport or _http_json
    try:
        data = post(
            TAVILY_SEARCH_URL,
            {"query": query, "max_results": max_results, "search_depth": "basic"},
            api_key=api_key,
            timeout_s=timeout_s,
        )
    except Exception as exc:  # noqa: BLE001 - network errors go back to the model
        return f"Error: search failed: {exc}"
    results = data.get("results") or []
    if not results:
        return f"По запросу «{query}» ничего не найдено."
    lines = [f"Результаты по запросу «{query}»:"]
    for index, item in enumerate(results, 1):
        lines.append(
            f"[{index}] {item.get('title', '(без названия)')}\n"
            f"{item.get('url', '')}\n"
            f"{str(item.get('content', ''))[:400]}"
        )
    sources = ", ".join(item.get("url", "") for item in results if item.get("url"))
    lines.append(f"Источники: {sources}")
    return "\n\n".join(lines)


def fetch_page(
    url: str,
    *,
    transport: Optional[GetTransport] = None,
    timeout_s: float = 20.0,
    max_chars: int = 8000,
) -> str:
    """Fetch a URL and return extracted readable text (capped)."""
    get = transport or _http_get
    try:
        raw = get(url, timeout_s=timeout_s)
    except Exception as exc:  # noqa: BLE001
        return f"Error: fetch '{url}' failed: {exc}"
    text = html_to_text(raw) if "<" in raw else raw
    text = text.strip()
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... (страница обрезана)"
    return f"[{url}]\n{text or '(пустая страница)'}"


def register_web_tools(
    registry,
    *,
    tavily_api_key: Optional[str] = None,
    search_transport: Optional[JsonTransport] = None,
    fetch_transport: Optional[GetTransport] = None,
) -> None:
    """Register ``web_search`` (B1) and ``fetch_page`` tools."""
    registry.register(
        "web_search",
        "Search the web (Tavily). Returns titled results with URLs and snippets. "
        "Always cite sources in the answer.",
        lambda arguments: web_search(
            str(arguments.get("query", "")),
            api_key=tavily_api_key,
            max_results=int(arguments.get("max_results", 5)),
            transport=search_transport,
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "search query"},
                "max_results": {"type": "integer", "description": "how many results (default 5)"},
            },
            "required": ["query"],
        },
    )
    registry.register(
        "fetch_page",
        "Fetch a web page by URL and return its readable text (capped).",
        lambda arguments: fetch_page(
            str(arguments.get("url", "")),
            transport=fetch_transport,
            max_chars=int(arguments.get("max_chars", 8000)),
        ),
        parameters={
            "type": "object",
            "properties": {"url": {"type": "string", "description": "page URL"}},
            "required": ["url"],
        },
    )
