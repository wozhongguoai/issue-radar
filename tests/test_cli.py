from __future__ import annotations

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from issue_radar.cli import build_parser, main, parse_ref


class RefParsingTests(unittest.TestCase):
    def test_owner_repo_hash_number(self):
        self.assertEqual(parse_ref("acme/widget#7"), ("acme/widget", 7))

    def test_full_issue_url(self):
        self.assertEqual(
            parse_ref("https://github.com/acme/widget/issues/42"),
            ("acme/widget", 42),
        )

    def test_garbage_exits(self):
        with self.assertRaises(SystemExit):
            parse_ref("just-some-text")


class ParserTests(unittest.TestCase):
    def test_command_is_required(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            build_parser().parse_args([])

    def test_find_defaults(self):
        args = build_parser().parse_args(["find"])
        self.assertEqual(args.command, "find")
        self.assertEqual(args.limit, 5)
        self.assertEqual(args.hours, 3.0)
        self.assertFalse(args.deep)

    def test_find_language_flag(self):
        args = build_parser().parse_args(["find", "-l", "go", "-n", "3", "--deep"])
        self.assertEqual(args.language, "go")
        self.assertEqual(args.limit, 3)
        self.assertTrue(args.deep)


class MainTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cache = str(Path(self.tmp.name) / "cache.json")

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_cache_stats(self):
        code, out, _ = self.run_cli(["cache", "--stats", "--cache-path", self.cache])
        self.assertEqual(code, 0)
        self.assertIn("Entries: 0", out)

    def test_cache_clear(self):
        code, out, _ = self.run_cli(["cache", "--clear", "--cache-path", self.cache])
        self.assertEqual(code, 0)
        self.assertIn("Cleared 0", out)

    def test_offline_plan_with_empty_cache_exits_4(self):
        code, _, err = self.run_cli(
            ["plan", "acme/widget#1", "--offline", "--cache-path", self.cache]
        )
        self.assertEqual(code, 4)
        self.assertIn("offline", err)


if __name__ == "__main__":
    unittest.main()
