from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from issue_radar.models import Issue, Repo, RepoSignals
from issue_radar.scoring import days_since, estimate_hours, issue_fitness, repo_health

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def make_repo(**overrides) -> Repo:
    base = dict(
        full_name="acme/widget",
        stars=1200,
        pushed_at=(NOW - timedelta(days=3)).isoformat().replace("+00:00", "Z"),
        open_issues=40,
        language="Python",
        license_spdx="MIT",
        html_url="https://github.com/acme/widget",
    )
    base.update(overrides)
    return Repo(**base)


def make_issue(**overrides) -> Issue:
    base = dict(
        repo="acme/widget",
        number=7,
        title="Typo in the README quickstart",
        url="https://github.com/acme/widget/issues/7",
        body="Step 2 says `pip instal` instead of `pip install`.\n\nExpected: correct command.",
        labels=("good first issue",),
        comments=1,
        updated_at=(NOW - timedelta(days=2)).isoformat().replace("+00:00", "Z"),
    )
    base.update(overrides)
    return Issue(**base)


class RepoHealthTests(unittest.TestCase):
    def test_fresh_friendly_repo_scores_high(self):
        score = repo_health(
            make_repo(),
            RepoSignals(
                merged_recent=20,
                closed_unmerged_recent=2,
                has_contributing=True,
                has_ci=True,
            ),
            NOW,
        )
        self.assertGreater(score.value, 75)
        self.assertTrue(any("pushed within the last week" in r for r in score.reasons))

    def test_stale_repo_loses_momentum(self):
        stale = make_repo(pushed_at="2024-01-01T00:00:00Z")
        fresh = repo_health(make_repo(), RepoSignals(), NOW)
        old = repo_health(stale, RepoSignals(), NOW)
        self.assertLess(old.value, fresh.value)
        self.assertTrue(any("stale" in r for r in old.reasons))

    def test_archived_repo_is_capped(self):
        score = repo_health(
            make_repo(archived=True),
            RepoSignals(merged_recent=50, has_ci=True, has_contributing=True),
            NOW,
        )
        self.assertLessEqual(score.value, 15.0)
        self.assertEqual(score.reasons[0].split(" —")[0], "ARCHIVED")

    def test_no_license_is_reported(self):
        score = repo_health(make_repo(license_spdx=None), RepoSignals(), NOW)
        self.assertIn("no clear license", score.reasons)

    def test_huge_backlog_is_penalised(self):
        busy = repo_health(make_repo(open_issues=12_000), RepoSignals(), NOW)
        calm = repo_health(make_repo(open_issues=40), RepoSignals(), NOW)
        self.assertLess(busy.value, calm.value)


class EstimateHoursTests(unittest.TestCase):
    def test_docs_typo_is_cheap(self):
        hours, reasons = estimate_hours(make_issue())
        self.assertLessEqual(hours, 1.5)
        self.assertTrue(any("docs" in r or "newcomer" in r for r in reasons))

    def test_hard_labelled_crash_is_expensive(self):
        issue = make_issue(
            title="Crash on startup after upgrade",
            body="Segfault in the parser. Traceback attached below.\n\n```\nfatal error\n```\n"
            "Regression since 2.1, race condition suspected in the memory leak path.",
            labels=("difficulty: hard",),
        )
        hours, _ = estimate_hours(issue)
        self.assertGreaterEqual(hours, 3.0)

    def test_hours_are_clamped(self):
        tiny = estimate_hours(make_issue(labels=("good first issue", "documentation"), body="x" * 10))
        self.assertGreaterEqual(tiny[0], 0.5)
        huge = estimate_hours(
            make_issue(
                title="Refactor architecture and fix race condition",
                body="y" * 5000,
                labels=("difficulty: hard",),
            )
        )
        self.assertLessEqual(huge[0], 12.0)

    def test_thin_description_costs_more(self):
        thin = estimate_hours(make_issue(body="fix it", labels=()))[0]
        rich = estimate_hours(make_issue(body="z" * 300, labels=()))[0]
        self.assertGreater(thin, rich)


class IssueFitnessTests(unittest.TestCase):
    def test_cheap_issue_fits_small_budget(self):
        score = issue_fitness(make_issue(), budget_hours=3, now=NOW)
        self.assertGreater(score.value, 55)
        self.assertTrue(any("budget" in r for r in score.reasons))

    def test_expensive_issue_does_not_fit(self):
        issue = make_issue(
            title="Refactor the scheduler and fix a race condition",
            body="This needs a redesign of the architecture. " + "detail " * 200,
            labels=("difficulty: hard",),
            comments=15,
            updated_at="2023-01-01T00:00:00Z",
        )
        score = issue_fitness(issue, budget_hours=2, now=NOW)
        self.assertLess(score.value, 30)
        self.assertTrue(any("beyond" in r or "stretch" in r for r in score.reasons))

    def test_old_issue_loses_freshness(self):
        old = make_issue(updated_at="2022-05-01T00:00:00Z")
        new = make_issue()
        self.assertGreater(
            issue_fitness(new, 3, NOW).value, issue_fitness(old, 3, NOW).value
        )


class HelperTests(unittest.TestCase):
    def test_days_since_handles_z_suffix(self):
        value = days_since("2026-12-14T12:00:00Z", NOW)
        self.assertAlmostEqual(value, 1.0, places=3)

    def test_days_since_garbage_is_none(self):
        self.assertIsNone(days_since("not-a-date", NOW))


if __name__ == "__main__":
    unittest.main()
