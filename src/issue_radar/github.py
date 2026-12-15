"""GitHub REST access, kept deliberately small and boring.

Two design choices worth knowing about:

* The HTTP layer is injected (``transport``). Tests pass a fake and never touch
  the network, so the suite runs offline and fast.
* Search endpoints have their own painfully low quota. We surface that as a
  typed error with the reset time instead of a mystery 403.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Iterable

from .cache import Cache
from .models import Issue, Repo

API = "https://api.github.com"
USER_AGENT = "issue-radar/0.1 (+https://github.com/wozhongguoai/issue-radar)"

Transport = Callable[[str, dict[str, str]], "tuple[int, dict[str, str], bytes]"]


class GitHubError(RuntimeError):
    """Any non-recoverable API problem."""


class NotFound(GitHubError):
    """404 — usually a typo in an owner/repo name."""


class OfflineMiss(GitHubError):
    """``--offline`` was requested but the answer was not cached."""


class RateLimited(GitHubError):
    def __init__(self, message: str, reset_at: float | None = None) -> None:
        super().__init__(message)
        self.reset_at = reset_at

    @property
    def retry_in_seconds(self) -> int | None:
        if self.reset_at is None:
            return None
        return max(0, int(self.reset_at - time.time()))


def urllib_transport(url: str, headers: dict[str, str], timeout: float = 20.0):
    """Default transport: a plain GET, no redirects surprises, no cookies."""
    request = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return (
                int(response.status),
                {k.lower(): v for k, v in response.headers.items()},
                response.read(),
            )
    except urllib.error.HTTPError as exc:  # 4xx/5xx still carry useful headers
        return (
            int(exc.code),
            {k.lower(): v for k, v in (exc.headers or {}).items()},
            exc.read(),
        )


def _key(path: str, params: dict | None) -> str:
    if not params:
        return path
    clean = {k: v for k, v in sorted(params.items()) if v is not None}
    return f"{path}?{urllib.parse.urlencode(clean)}"


class GitHubClient:
    """Minimal client with ETag caching and typed errors."""

    def __init__(
        self,
        token: str | None = None,
        cache: Cache | None = None,
        transport: Transport | None = None,
        *,
        offline: bool = False,
        sleep=time.sleep,
    ) -> None:
        self.token = token or os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        self.cache = cache if cache is not None else Cache()
        self.transport = transport or urllib_transport
        self.offline = offline
        self._sleep = sleep
        self.rate_remaining: int | None = None
        self.rate_reset: float | None = None

    # -- request plumbing ------------------------------------------------
    def _headers(self, etag: str | None = None) -> dict[str, str]:
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        if etag:
            headers["If-None-Match"] = etag
        return headers

    def _note_rate(self, headers: dict[str, str]) -> None:
        remaining = headers.get("x-ratelimit-remaining")
        reset = headers.get("x-ratelimit-reset")
        if remaining is not None:
            try:
                self.rate_remaining = int(remaining)
            except ValueError:
                pass
        if reset is not None:
            try:
                self.rate_reset = float(reset)
            except ValueError:
                pass

    def _request(self, path: str, params: dict | None = None) -> dict:
        url = f"{API}{path}"
        if params:
            clean = {k: v for k, v in params.items() if v is not None}
            if clean:
                url = f"{url}?{urllib.parse.urlencode(clean)}"

        key = _key(path, params)
        stale = self.cache.get(key, ignore_ttl=True)
        fresh = self.cache.get(key)

        if self.offline:
            if stale is None:
                raise OfflineMiss(f"--offline: no cached response for {key}")
            return stale["data"]

        # A fresh cache hit must not touch the network at all — that is the
        # entire point of the cache, given how small the unauthenticated quota is.
        if fresh is not None:
            return fresh["data"]

        cached = stale
        etag = cached.get("etag") if cached else None

        status, headers, body = 0, {}, b""
        for attempt in range(3):
            status, headers, body = self.transport(url, self._headers(etag))
            self._note_rate(headers)
            if status < 500:
                break
            if attempt < 2:
                self._sleep(0.8 * (attempt + 1))
        else:
            raise GitHubError(f"GitHub kept returning {status} for {path}")

        if status == 304 and cached is not None:
            self.cache.put(_key(path, params), cached["data"], etag)
            return cached["data"]

        if status == 404:
            raise NotFound(f"Not found: {path}")

        if status in (403, 429) and self.rate_remaining == 0:
            raise RateLimited(
                "GitHub rate limit exhausted"
                + ("" if self.token else " (set GITHUB_TOKEN to get 30x more)"),
                self.rate_reset,
            )

        if status >= 400:
            detail = body.decode("utf-8", "replace")[:300]
            raise GitHubError(f"HTTP {status} for {path}: {detail}")

        try:
            data = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise GitHubError(f"Malformed JSON from {path}: {exc}") from exc

        self.cache.put(_key(path, params), data, headers.get("etag"))
        return data

    # -- high level helpers ---------------------------------------------
    def repo(self, full_name: str) -> Repo:
        return Repo.from_api(self._request(f"/repos/{full_name}"))

    def issue(self, full_name: str, number: int) -> Issue:
        payload = self._request(f"/repos/{full_name}/issues/{number}")
        payload = {**payload, "repository_url": f"{API}/repos/{full_name}"}
        return Issue.from_api(payload)

    def search_repositories(self, query: str, per_page: int = 20) -> list[Repo]:
        payload = self._request(
            "/search/repositories",
            {"q": query, "sort": "updated", "order": "desc", "per_page": per_page},
        )
        return [Repo.from_api(item) for item in payload.get("items", [])]

    def search_issues(self, query: str, per_page: int = 20) -> list[Issue]:
        payload = self._request(
            "/search/issues",
            {
                "q": query,
                "sort": "updated",
                "order": "desc",
                "per_page": per_page,
            },
        )
        return [Issue.from_api(item) for item in payload.get("items", [])]

    def count(self, query: str) -> int:
        """``total_count`` for a search query — one request, no pagination."""
        payload = self._request("/search/issues", {"q": query, "per_page": 1})
        return int(payload.get("total_count") or 0)

    def exists(self, full_name: str, path: str, ref: str | None = None) -> bool:
        try:
            self._request(f"/repos/{full_name}/contents/{path}", {"ref": ref})
            return True
        except NotFound:
            return False
        except GitHubError:
            return False

    def contents(self, full_name: str, path: str = "", ref: str | None = None) -> list[str]:
        """Names at the top level of ``path``; empty list when absent."""
        try:
            payload = self._request(f"/repos/{full_name}/contents/{path}", {"ref": ref})
        except NotFound:
            return []
        if not isinstance(payload, list):
            return []
        return [str(item.get("name", "")) for item in payload if item.get("name")]

    def file_text(self, full_name: str, path: str, ref: str | None = None) -> str | None:
        """Raw text of a small file, or ``None`` when it cannot be read.

        The API returns base64 for regular files and a ``download_url`` for
        anything large; only the first form is supported, which is fine for
        manifests such as ``pyproject.toml``.
        """
        import base64
        import binascii

        try:
            payload = self._request(f"/repos/{full_name}/contents/{path}", {"ref": ref})
        except (NotFound, GitHubError):
            return None
        if not isinstance(payload, dict):
            return None
        blob = payload.get("content")
        if not blob or payload.get("encoding") != "base64":
            return None
        try:
            return base64.b64decode(blob).decode("utf-8", "replace")
        except (binascii.Error, ValueError):
            return None


def describe_rate_limit(client: GitHubClient) -> str:
    """Human readable quota state, used by the CLI footer."""
    if client.rate_remaining is None:
        return "rate limit state unknown (nothing fetched yet)"
    text = f"{client.rate_remaining} requests left"
    if client.rate_reset and client.rate_remaining == 0:
        wait = max(0, int(client.rate_reset - time.time()))
        text += f", resets in {wait // 60}m{wait % 60:02d}s"
    if not client.token:
        text += " — export GITHUB_TOKEN for 30x the quota"
    return text


def batched(items: Iterable, size: int):
    """Yield consecutive chunks. Handy when throttling per-item requests."""
    chunk: list = []
    for item in items:
        chunk.append(item)
        if len(chunk) >= size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk
