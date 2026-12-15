"""Command line entry point.

Windows note: Chinese Windows consoles default to a legacy code page, so
stdout/stderr are forced to UTF-8 here. Without this, any non-ASCII issue
title raises ``UnicodeEncodeError`` mid-report.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from . import __version__
from .cache import Cache, NullCache, default_cache_path
from .discovery import FindOptions, find_candidates
from .github import (
    GitHubClient,
    GitHubError,
    NotFound,
    OfflineMiss,
    RateLimited,
    describe_rate_limit,
)
from .plan import Plan, detect
from .render import render_report, render_shortlist
from .scoring import estimate_hours, issue_fitness, repo_health

REF_PATTERN = re.compile(
    r"(?:https?://github\.com/)?(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:/issues/|#)(?P<number>\d+)"
)


def _utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
        except (AttributeError, ValueError):
            pass


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="issue-radar",
        description=(
            "Find open-source issues you can actually fix. Ranks repositories by "
            "responsiveness and issues by effort, instead of filtering by label alone."
        ),
        epilog="Set GITHUB_TOKEN to raise the API quota from 60 to 5000 requests/hour.",
    )
    parser.add_argument("--version", action="version", version=f"issue-radar {__version__}")

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--token", help="GitHub token (default: $GITHUB_TOKEN or $GH_TOKEN)")
    common.add_argument("--offline", action="store_true", help="Use only cached responses")
    common.add_argument("--cache-path", type=Path, help=f"Cache file (default: {default_cache_path()})")
    common.add_argument("--no-cache", action="store_true", help="Do not read or write the cache")

    sub = parser.add_subparsers(dest="command", required=True)

    find = sub.add_parser("find", parents=[common], help="Rank repositories and issues for you")
    find.add_argument("-l", "--lang", dest="language", help="e.g. python, rust, go, typescript")
    find.add_argument("-t", "--topic", help="GitHub topic filter, e.g. cli, testing")
    find.add_argument("--min-stars", type=int, default=300)
    find.add_argument("--max-stars", type=int, default=50_000)
    find.add_argument("-H", "--hours", type=float, default=3.0, help="Time budget per issue")
    find.add_argument("-n", "--limit", type=int, default=5, help="How many repositories to inspect")
    find.add_argument("--issues-per-repo", type=int, default=3)
    find.add_argument(
        "--deep",
        action="store_true",
        help="Also measure merge throughput and project hygiene (costs extra requests)",
    )
    find.add_argument("-o", "--out", type=Path, help="Write the Markdown report to a file")
    find.add_argument("--format", choices=("md", "short"), default="md")
    find.add_argument("--print-queries", action="store_true", help="Show the GitHub queries used")
    find.set_defaults(func=cmd_find)

    plan = sub.add_parser(
        "plan", parents=[common], help="Build a step-by-step plan for one issue"
    )
    plan.add_argument("ref", help="owner/repo#123 or an issue URL")
    plan.add_argument("-H", "--hours", type=float, default=3.0)
    plan.add_argument("-o", "--out", type=Path)
    plan.set_defaults(func=cmd_plan)

    cache = sub.add_parser("cache", parents=[common], help="Inspect or clear the local cache")
    cache.add_argument("--clear", action="store_true", help="Delete all cached responses")
    cache.add_argument("--stats", action="store_true", help="Show entry count and path")
    cache.set_defaults(func=cmd_cache)
    return parser


def _client(args: argparse.Namespace) -> GitHubClient:
    if args.no_cache:
        return GitHubClient(
            token=args.token, cache=NullCache(), offline=args.offline
        )
    return GitHubClient(
        token=args.token,
        cache=Cache(path=args.cache_path) if args.cache_path else Cache(),
        offline=args.offline,
    )


def cmd_find(args: argparse.Namespace) -> int:
    options = FindOptions(
        language=args.language,
        topic=args.topic,
        min_stars=args.min_stars,
        max_stars=args.max_stars,
        limit=args.limit,
        issues_per_repo=args.issues_per_repo,
        hours=args.hours,
        deep=args.deep,
    )
    client = _client(args)
    result = find_candidates(client, options)
    client.cache.save()

    if args.format == "short":
        output = render_shortlist(result.candidates)
    else:
        output = render_report(result, options, client)

    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8", newline="\n")
        print(f"Wrote {args.out}", file=sys.stderr)
    else:
        print(output)

    if args.print_queries:
        for label, query in result.queries.items():
            print(f"[query] {label}: {query}", file=sys.stderr)
    if not result.candidates:
        print("No candidates found. Try --min-stars 100 or --hours 6.", file=sys.stderr)
    return 0


def parse_ref(text: str) -> tuple[str, int]:
    match = REF_PATTERN.search(text.strip())
    if not match:
        raise SystemExit(
            f"Could not parse '{text}'. Use owner/repo#123 or a GitHub issue URL."
        )
    return f"{match.group('owner')}/{match.group('repo')}", int(match.group("number"))


def cmd_plan(args: argparse.Namespace) -> int:
    from .plan import render_plan

    full_name, number = parse_ref(args.ref)
    client = _client(args)

    repo = client.repo(full_name)
    issue = client.issue(full_name, number)
    chain = detect(client, repo)
    client.cache.save()

    hours, _ = estimate_hours(issue)
    plan = Plan(
        repo=repo,
        issue=issue,
        chain=chain,
        hours=hours,
        budget=args.hours,
        reasons=issue_fitness(issue, args.hours).reasons,
    )
    output = render_plan(plan)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(output, encoding="utf-8", newline="\n")
        print(f"Wrote {args.out}", file=sys.stderr)
    else:
        print(output)
    return 0


def cmd_cache(args: argparse.Namespace) -> int:
    cache = Cache(path=args.cache_path) if args.cache_path else Cache()
    if args.clear:
        removed = cache.clear()
        print(f"Cleared {removed} cached responses ({cache.path})")
        return 0
    print(f"Cache: {cache.path}")
    print(f"Entries: {len(cache)}")
    print(f"TTL: {cache.ttl // 3600}h")
    return 0


def main(argv: list[str] | None = None) -> int:
    _utf8_stdio()
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    try:
        return int(args.func(args))
    except RateLimited as exc:
        wait = exc.retry_in_seconds
        hint = f" Try again in {wait // 60} min." if wait else ""
        print(f"rate limited: {exc}.{hint}", file=sys.stderr)
        print("Tip: export GITHUB_TOKEN=... to raise the quota to 5000/hour.", file=sys.stderr)
        return 3
    except OfflineMiss as exc:
        print(f"offline: {exc}", file=sys.stderr)
        return 4
    except NotFound as exc:
        print(f"not found: {exc}", file=sys.stderr)
        return 5
    except GitHubError as exc:
        print(f"github error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("interrupted", file=sys.stderr)
        return 130


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
