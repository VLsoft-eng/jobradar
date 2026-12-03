"""Web tools tests with injected transports (ticket B1, offline)."""
from __future__ import annotations

import unittest

from agent_core.tools.registry import ToolRegistry
from agent_core.tools.web import fetch_page, html_to_text, register_web_tools, web_search

HTML = """
<html><head><title>t</title><style>.x{}</style></head>
<body><h1>Заголовок</h1><p>Первый   абзац</p><script>evil()</script><p>Второй абзац</p></body></html>
"""


def fake_search_transport(url, payload, *, api_key=None, timeout_s=15):
    assert payload["query"] == "python стажировка"
    return {
        "results": [
            {"title": "Вакансия A", "url": "https://a.example/vac", "content": "python 3.12"},
            {"title": "Вакансия B", "url": "https://b.example/vac", "content": "django"},
        ]
    }


def failing_transport(*args, **kwargs):
    raise RuntimeError("network down")


class WebSearchTest(unittest.TestCase):
    def test_no_api_key_configured(self):
        result = web_search("query", api_key=None)
        self.assertIn("TAVILY_API_KEY", result)
        self.assertTrue(result.startswith("Error"))

    def test_results_with_sources(self):
        result = web_search("python стажировка", api_key="k", transport=fake_search_transport)
        self.assertIn("[1] Вакансия A", result)
        self.assertIn("https://b.example/vac", result)
        self.assertIn("Источники: https://a.example/vac, https://b.example/vac", result)

    def test_empty_results(self):
        result = web_search("q", api_key="k", transport=lambda *a, **kw: {"results": []})
        self.assertIn("ничего не найдено", result)

    def test_transport_failure_is_error_text(self):
        result = web_search("q", api_key="k", transport=failing_transport)
        self.assertIn("network down", result)

    def test_html_to_text_drops_script_and_style(self):
        text = html_to_text(HTML)
        self.assertIn("Заголовок", text)
        self.assertIn("Первый абзац", text)
        self.assertNotIn("evil", text)
        self.assertNotIn(".x{}", text)


class FetchPageTest(unittest.TestCase):
    def test_extracts_text(self):
        result = fetch_page("https://example.com/page", transport=lambda url, **kw: HTML)
        self.assertIn("[https://example.com/page]", result)
        self.assertIn("Второй абзац", result)
        self.assertNotIn("evil", result)

    def test_caps_long_pages(self):
        result = fetch_page("https://e.com", transport=lambda url, **kw: "слово " * 5000, max_chars=200)
        self.assertIn("(страница обрезана)", result)
        self.assertLess(len(result), 400)

    def test_fetch_failure_is_error_text(self):
        result = fetch_page("https://e.com", transport=failing_transport)
        self.assertIn("Error: fetch", result)

    def test_registry_integration(self):
        registry = ToolRegistry()
        register_web_tools(
            registry,
            tavily_api_key="k",
            search_transport=fake_search_transport,
            fetch_transport=lambda url, **kw: HTML,
        )
        search_out, ok = registry.execute("web_search", '{"query": "python стажировка"}')
        self.assertTrue(ok)
        self.assertIn("Вакансия A", search_out)
        fetch_out, _ = registry.execute("fetch_page", '{"url": "https://example.com"}')
        self.assertIn("Заголовок", fetch_out)

    def test_registry_without_key_reports_config_error(self):
        registry = ToolRegistry()
        register_web_tools(registry, tavily_api_key=None)
        result, _ = registry.execute("web_search", '{"query": "x"}')
        self.assertIn("TAVILY_API_KEY", result)


if __name__ == "__main__":
    unittest.main()
