from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from issue_radar.cache import Cache, NullCache
from issue_radar.github import (
    GitHubClient,
    GitHubError,
    NotFound,
    OfflineMiss,
    RateLimited,
)


class FakeTransport:
    """Records every call and replays scripted responses."""

    def __init__(self, handler):
        self.handler = handler
        self.calls: list[tuple[str, dict]] = []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        status, payload, extra = self.handler(url, headers)
        body = b"" if payload is None else json.dumps(payload).encode("utf-8")
        response_headers = {"content-type": "application/json"}
        response_headers.update(extra or {})
        return status, response_headers, body


def ok(payload, etag='"v1"'):
    return 200, payload, {"etag": etag}


class ClientTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Cache(path=Path(self.tmp.name) / "cache.json", ttl=3600)

    def client(self, handler, **kwargs):
        transport = FakeTransport(handler)
        client = GitHubClient(cache=self.cache, transport=transport, **kwargs)
        return client, transport


class CachingTests(ClientTestCase):
    def test_second_call_hits_cache_not_network(self):
        client, transport = self.client(lambda url, h: ok({"stargazers_count": 1}))
        first = client._request("/repos/acme/widget")
        second = client._request("/repos/acme/widget")
        self.assertEqual(first, second)
        self.assertEqual(len(transport.calls), 1)

    def test_etag_is_sent_and_304_reuses_payload(self):
        responses = iter(
            [
                ok({"full_name": "acme/widget"}, etag='"abc"'),
                (304, None, {"etag": '"abc"'}),
            ]
        )
        client, transport = self.client(lambda url, h: next(responses))
        client._request("/repos/acme/widget")
        # Windows' time.time() is coarse, so 0 would still count as "fresh"
        # within the same tick; a negative TTL expires unconditionally.
        client.cache.ttl = -1  # force revalidation on the second call
        data = client._request("/repos/acme/widget")
        self.assertEqual(data["full_name"], "acme/widget")
        self.assertEqual(transport.calls[1][1].get("If-None-Match"), '"abc"')

    def test_offline_reads_cache(self):
        client, _ = self.client(lambda url, h: ok({"a": 1}))
        client._request("/repos/acme/widget")
        client.offline = True
        self.assertEqual(client._request("/repos/acme/widget"), {"a": 1})

    def test_offline_miss_is_typed(self):
        client, _ = self.client(lambda url, h: ok({"a": 1}), offline=True)
        with self.assertRaises(OfflineMiss):
            client._request("/repos/acme/widget")

    def test_null_cache_never_creates_files(self):
        cache = NullCache()
        cache.put("k", {"v": 1}, etag="x")
        cache.save()
        self.assertEqual(cache.get("k")["data"], {"v": 1})


class ErrorTests(ClientTestCase):
    def test_404_becomes_not_found(self):
        client, _ = self.client(lambda url, h: (404, {"message": "Not Found"}, {}))
        with self.assertRaises(NotFound):
            client.repo("acme/missing")

    def test_rate_limit_is_reported_with_reset(self):
        def handler(url, h):
            return (
                403,
                {"message": "API rate limit exceeded"},
                {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999999999"},
            )

        client, _ = self.client(handler)
        with self.assertRaises(RateLimited) as ctx:
            client.repo("acme/widget")
        self.assertIsNotNone(ctx.exception.reset_at)

    def test_server_errors_are_retried_then_raise(self):
        calls = {"n": 0}

        def handler(url, h):
            calls["n"] += 1
            return 502, {"message": "bad gateway"}, {}

        client, _ = self.client(handler, sleep=lambda _: None)
        with self.assertRaises(GitHubError):
            client.repo("acme/widget")
        self.assertEqual(calls["n"], 3)

    def test_token_is_sent_as_bearer(self):
        client, transport = self.client(lambda url, h: ok({"full_name": "a/b"}))
        client.token = "secret"
        client._request("/repos/a/b")
        self.assertEqual(transport.calls[0][1]["Authorization"], "Bearer secret")


class QueryTests(ClientTestCase):
    def test_search_issues_parses_items(self):
        payload = {
            "items": [
                {
                    "number": 12,
                    "title": "Fix docs",
                    "html_url": "https://github.com/acme/widget/issues/12",
                    "repository_url": "https://api.github.com/repos/acme/widget",
                    "labels": [{"name": "good first issue"}],
                    "comments": 2,
                    "body": "typo",
                }
            ]
        }
        client, transport = self.client(lambda url, h: ok(payload))
        issues = client.search_issues('repo:acme/widget is:issue is:open label:"good first issue"')
        self.assertEqual(len(issues), 1)
        self.assertEqual(issues[0].ref, "acme/widget#12")
        self.assertEqual(issues[0].labels, ("good first issue",))
        url = transport.calls[0][0]
        self.assertTrue(url.startswith("https://api.github.com/search/issues?"))
        self.assertIn("q=", url)
        self.assertIn("per_page=20", url)

    def test_count_returns_total_only(self):
        client, _ = self.client(lambda url, h: ok({"total_count": 42, "items": []}))
        self.assertEqual(client.count("repo:a/b is:pr is:merged"), 42)

    def test_contents_returns_names(self):
        client, _ = self.client(
            lambda url, h: ok([{"name": "README.md"}, {"name": "src"}])
        )
        self.assertEqual(client.contents("a/b"), ["README.md", "src"])

    def test_contents_missing_path_is_empty(self):
        client, _ = self.client(lambda url, h: (404, {}, {}))
        self.assertEqual(client.contents("a/b", "docs"), [])


if __name__ == "__main__":
    unittest.main()
