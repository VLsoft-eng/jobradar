"""GitHub API helpers (ticket B5) - stdlib only, token from env/config.

All functions return human-readable tool text; network/HTTP errors come
back as ``Error: ...`` strings. ``base_url`` is injectable for tests
(fake API server instead of the real api.github.com).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

GITHUB_API = "https://api.github.com"
DEFAULT_USER_AGENT = "JobRadar-Agent/0.1 (+https://github.com/VLsoft-eng/jobradar)"


class GitHubError(RuntimeError):
    pass


def gh_get(
    path: str,
    *,
    token: Optional[str] = None,
    base_url: str = GITHUB_API,
    timeout_s: float = 15.0,
    accept: str = "application/vnd.github+json",
) -> Any:
    """GET {base_url}{path}; parsed JSON (or text for raw accepts)."""
    headers = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": accept,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(f"{base_url.rstrip('/')}{path}", headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise GitHubError(f"GitHub API HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GitHubError(f"GitHub API unreachable: {exc}") from exc
    if "raw" in accept:
        return raw.decode("utf-8", errors="replace")
    return json.loads(raw.decode("utf-8"))


def _cfg(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "token": kwargs.get("token"),
        "base_url": kwargs.get("base_url", GITHUB_API),
        "timeout_s": float(kwargs.get("timeout_s", 15.0)),
    }


def get_profile(username: str, **cfg) -> str:
    data = gh_get(f"/users/{username}", **_cfg(cfg))
    lines = [
        f"GitHub профиль: {data.get('login', username)}",
        f"- имя: {data.get('name') or '(не указано)'}",
        f"- bio: {data.get('bio') or '(нет)'}",
        f"- публичных репозиториев: {data.get('public_repos', '?')}",
        f"- подписчиков: {data.get('followers', '?')}",
        f"- профиль: {data.get('html_url', '')}",
    ]
    if data.get("blog"):
        lines.append(f"- блог: {data['blog']}")
    return "\n".join(lines)


def get_repos(username: str, limit: int = 10, **cfg) -> str:
    items: List[Dict[str, Any]] = gh_get(f"/users/{username}/repos", **_cfg(cfg))
    if not items:
        return f"У {username} нет публичных репозиториев."
    items = sorted(items, key=lambda r: r.get("stargazers_count", 0), reverse=True)[:limit]
    lines = [f"Репозитории {username} (топ-{len(items)} по звёздам):"]
    for repo in items:
        lines.append(
            f"- {repo.get('full_name', '?')} ★{repo.get('stargazers_count', 0)} "
            f"[{repo.get('language') or '—'}] обновлён {str(repo.get('updated_at', '?'))[:10]}"
        )
    return "\n".join(lines)


def get_repo(owner: str, repo: str, **cfg) -> str:
    data = gh_get(f"/repos/{owner}/{repo}", **_cfg(cfg))
    return "\n".join(
        [
            f"Репозиторий {data.get('full_name', f'{owner}/{repo}')}",
            f"- описание: {data.get('description') or '(нет)'}",
            f"- ★{data.get('stargazers_count', 0)} | язык: {data.get('language') or '—'}",
            f"- ветка по умолчанию: {data.get('default_branch', '?')}",
            f"- обновлён: {str(data.get('updated_at', '?'))[:10]}",
            f"- URL: {data.get('html_url', '')}",
        ]
    )


def get_readme(owner: str, repo: str, max_chars: int = 4000, **cfg) -> str:
    config = _cfg(cfg)
    config["accept"] = "application/vnd.github.raw"
    text = gh_get(f"/repos/{owner}/{repo}/readme", **config)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n... (README обрезан)"
    return f"README {owner}/{repo}:\n{text}"


def get_activity(username: str, limit: int = 10, **cfg) -> str:
    events: List[Dict[str, Any]] = gh_get(f"/users/{username}/events", **_cfg(cfg))
    if not events:
        return f"У {username} нет недавних событий."
    lines = [f"Недавняя активность {username}:"]
    for event in events[:limit]:
        lines.append(f"- {event.get('type', '?')} → {event.get('repo', {}).get('name', '?')} ({str(event.get('created_at', '?'))[:10]})")
    return "\n".join(lines)
