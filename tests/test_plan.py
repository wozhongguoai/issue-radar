from __future__ import annotations

import unittest

from issue_radar.models import Issue, Repo
from issue_radar.plan import Plan, _suggest_action, from_files, render_plan

PYPROJECT = "[project]\nname = 'demo'\n"

NODE_PACKAGE = '{"name": "demo", "scripts": {"test": "vitest"}}'

WORKFLOW = """name: ci
on: [push]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - run: pip install -e .
      - run: pytest -q --maxfail=1
"""


class FromFilesTests(unittest.TestCase):
    def test_python_project(self):
        chain = from_files({"pyproject.toml": PYPROJECT})
        self.assertEqual(chain.language, "python")
        self.assertIn("pip install", chain.install or "")
        self.assertEqual(chain.test, "python -m pytest")

    def test_ci_command_wins(self):
        chain = from_files(
            {"pyproject.toml": PYPROJECT, ".github/workflows/ci.yml": WORKFLOW}
        )
        self.assertEqual(chain.test, "pytest -q --maxfail=1")
        self.assertTrue(chain.test_from_ci)

    def test_node_project(self):
        chain = from_files({"package.json": NODE_PACKAGE})
        self.assertEqual(chain.language, "node")
        self.assertEqual(chain.install, "npm ci")
        self.assertEqual(chain.test, "npm test")

    def test_rust_project(self):
        chain = from_files({"Cargo.toml": "[package]\nname='x'\n"})
        self.assertEqual(chain.language, "rust")
        self.assertEqual(chain.test, "cargo test")
        self.assertTrue(any("clippy" in note for note in chain.notes))

    def test_unknown_project_is_honest(self):
        chain = from_files({})
        self.assertEqual(chain.language, None)
        self.assertFalse(chain.is_known)
        self.assertFalse(chain.test)

    def test_python_venv_mentions_windows(self):
        chain = from_files({"pyproject.toml": PYPROJECT})
        self.assertIn("Windows", chain.activate or "")
        self.assertIn("Scripts", chain.activate or "")


class RenderPlanTests(unittest.TestCase):
    def setUp(self):
        self.repo = Repo(
            full_name="acme/widget",
            stars=1234,
            pushed_at="2026-12-14T00:00:00Z",
            open_issues=10,
            language="Python",
            html_url="https://github.com/acme/widget",
        )
        self.issue = Issue(
            repo="acme/widget",
            number=7,
            title="Add CSV export",
            url="https://github.com/acme/widget/issues/7",
            body="It would be nice to export results as CSV.",
            labels=("good first issue",),
        )

    def test_plan_contains_commands_and_links(self):
        plan = Plan(
            repo=self.repo,
            issue=self.issue,
            chain=from_files({"pyproject.toml": PYPROJECT}),
            hours=1.5,
            budget=3.0,
            reasons=("labelled newcomer-friendly",),
        )
        text = render_plan(plan)
        self.assertIn("python -m pytest", text)
        self.assertIn("https://github.com/acme/widget/issues/7", text)
        self.assertIn("Fixes #<number>", text)
        self.assertIn("git switch -c fix/7-short-description", text)
        self.assertIn("Why this is a reasonable pick", text)

    def test_warns_when_toolchain_unknown(self):
        plan = Plan(
            repo=self.repo,
            issue=self.issue,
            chain=from_files({}),
            hours=2.0,
            budget=3.0,
        )
        text = render_plan(plan)
        self.assertIn("no install/test command was detected", text)
        self.assertIn("CONTRIBUTING.md", text)

    def test_suggest_action_varies_with_title(self):
        self.assertIn("reproduce", _suggest_action(Issue("a/b", 1, "Fix crash on save", "")))
        self.assertIn("smallest working version", _suggest_action(Issue("a/b", 2, "Add dark mode", "")))


if __name__ == "__main__":
    unittest.main()
