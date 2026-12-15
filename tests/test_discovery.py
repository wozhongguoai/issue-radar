from __future__ import annotations

import json
import tempfile
import unittest
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

from issue_radar.cache import Cache
from issue_radar.discovery import FindOptions, enrich, find_candidates
from issue_radar.github import GitHubClient

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def repo_payload(name, stars, *, archived=False, pushed="2026-12-14T00:00:00Z"):
    return {
        "full_name": name,
        "stargazers_count": stars,
        "pushed_at": pushed,
        "open_issues_count": 30,
        "language": "Python",
        "description": "demo",
        "license": {"spdx_id": "MIT"},
        "archived": archived,
        "default_branch": "main",
        "topics": ["cli"],
        "html_url": f"https://github.com/{name}",
    }


def issue_payload(name, number, title, *, labels=("good first issue",), comments=1, body="", updated="2026-12-14T00:00:00Z"):
    return {
        "number": number,
        "title": title,
        "html_url": f"https://github.com/{name}/issues/{number}",
        "repository_url": f"https://api.github.com/repos/{name}",
        "labels": [{"name": label} for label in labels],
        "comments": comments,
        "body": body,
        "created_at": "2026-11-01T00:00:00Z",
        "updated_at": updated,
    }


class Router:
    """Tiny in-memory GitHub: routes by endpoint and query string."""

    def __init__(self, repos, issues, counts=None):
        self.repos = repos
        self.issues = issues
        self.counts = counts or {}
        self.calls: list[str] = []

    def __call__(self, url, headers):
        self.calls.append(url)
        parsed = urllib.parse.urlparse(url)
        params = urllib.parse.parse_qs(parsed.query)
        query = (params.get("q") or [""])[0]

        if parsed.path == "/search/repositories":
            payload = {"items": self.repos}
        elif parsed.path == "/search/issues":
            if "is:issue" in query:
                payload = {"items": self.issues}
            else:
                total = next(
                    (value for needle, value in self.counts.items() if needle in query), 0
                )
                payload = {"total_count": total, "items": []}
        elif parsed.path.endswith("/contents/") or "/contents" in parsed.path:
            payload = [{"name": "CONTRIBUTING.md"}, {"name": ".github"}]
        else:
            payload = {}
        return 200, {"content-type": "application/json"}, json.dumps(payload).encode()


class FindCandidatesTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = Cache(path=Path(self.tmp.name) / "c.json")

    def build(self, repos, issues, options=None, counts=None):
        router = Router(repos, issues, counts)
        client = GitHubClient(cache=self.cache, transport=router)
        options = options or FindOptions(language="python", limit=2)
        result = find_candidates(client, options, now=NOW)
        return result, router

    def test_archived_repo_is_skipped(self):
        repos = [repo_payload("dead/project", 9000, archived=True)]
        result, router = self.build(repos, [])
        self.assertEqual(result.candidates, [])
        self.assertTrue(any("archived" in s for s in result.skipped))
        # Only the repository search ran; the archived repo was never inspected.
        self.assertEqual(len([c for c in router.calls if "/search/issues" in c]), 0)

    def test_repo_without_issues_is_reported(self):
        result, _ = self.build([repo_payload("acme/widget", 1200)], [])
        self.assertEqual(result.candidates, [])
        self.assertTrue(any("no unassigned newcomer issues" in s for s in result.skipped))

    def test_candidate_ranks_cheap_issue_first(self):
        repos = [repo_payload("acme/widget", 1200)]
        issues = [
            issue_payload(
                "acme/widget",
                1,
                "Refactor the scheduler and fix race condition",
                labels=("difficulty: hard",),
                body="crash regression performance architecture " * 20,
                comments=14,
                updated="2023-01-01T00:00:00Z",
            ),
            issue_payload(
                "acme/widget",
                2,
                "Typo in README",
                body="`pip instal` should be `pip install`.",
            ),
        ]
        result, _ = self.build(repos, issues)
        self.assertEqual(len(result.candidates), 2)
        self.assertEqual(result.candidates[0].issue.number, 2)
        self.assertGreater(result.candidates[0].total, result.candidates[1].total)

    def test_deep_enrichment_measures_merge_ratio(self):
        repos = [repo_payload("acme/widget", 5000)]
        issues = [issue_payload("acme/widget", 3, "Docs fix", body="x " * 100)]
        counts = {"is:pr is:merged": 18, "is:unmerged": 2}
        result, router = self.build(
            repos, issues, FindOptions(limit=1, deep=True), counts=counts
        )
        candidate = result.candidates[0]
        self.assertEqual(candidate.signals.merged_recent, 18)
        self.assertEqual(candidate.signals.closed_unmerged_recent, 2)
        self.assertTrue(candidate.signals.has_contributing)
        self.assertTrue(
            any("merged PRs recently" in reason for reason in candidate.repo_score.reasons)
        )
        # deep mode spends extra search requests (issues + two PR counts),
        # which is why it is opt-in
        self.assertGreaterEqual(len([c for c in router.calls if "/search/issues" in c]), 3)

    def test_issue_query_asks_for_unassigned_newcomer_labels(self):
        options = FindOptions()
        query = options.issue_query("acme/widget")
        self.assertIn("repo:acme/widget", query)
        self.assertIn("is:issue", query)
        self.assertIn("is:open", query)
        self.assertIn("no:assignee", query)
        self.assertIn('"good first issue"', query)

    def test_repo_query_requires_newcomer_issues(self):
        query = FindOptions(language="rust", topic="cli").repo_query(NOW)
        self.assertIn("language:rust", query)
        self.assertIn("good-first-issues:>1", query)
        self.assertIn("topic:cli", query)
        self.assertIn("archived:false", query)

    def test_deep_enrichment_survives_search_failure(self):
        from issue_radar.models import Repo

        class Broken(GitHubClient):
            def count(self, query):  # noqa: D102
                raise RuntimeError("search quota gone")

            def contents(self, full_name, path="", ref=None):  # noqa: D102
                return ["CONTRIBUTING.md", "Makefile"]

        client = Broken(cache=self.cache)
        signals = enrich(client, Repo("a/b", 1, "", 0, default_branch="main"))
        self.assertEqual(signals.merged_recent, 0)
        self.assertTrue(signals.has_contributing)
        self.assertTrue(signals.has_ci)


if __name__ == "__main__":
    unittest.main()
