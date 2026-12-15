"""Discovery: repository-first, not label-first.

The common advice is "filter GitHub by label:good first issue". Measured on
2026-12, that query returns ~70k open issues and the freshest page is almost
entirely repositories with a handful of stars and no users — work nobody will
ever see. So we invert the order:

1. find repositories that are *alive and friendly* and already advertise
   newcomer issues (``good-first-issues:>N`` is a repository search qualifier),
2. then pull the specific unassigned issues from those repositories.

Quota note: every repository costs one search request, so the defaults are
deliberately small and ``--deep`` is opt-in.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .github import GitHubClient
from .models import Candidate, Issue, Repo, RepoSignals
from .scoring import days_since, issue_fitness, repo_health

NEWCOMER_LABELS = (
    "good first issue",
    "good-first-issue",
    "first timers only",
    "first-timers-only",
    "beginner friendly",
    "easy",
)


@dataclass
class FindOptions:
    language: str | None = None
    topic: str | None = None
    min_stars: int = 300
    max_stars: int = 50_000
    limit: int = 5
    issues_per_repo: int = 3
    hours: float = 3.0
    deep: bool = False
    max_stale_days: int = 120
    labels: tuple[str, ...] = NEWCOMER_LABELS

    def repo_query(self, now: datetime | None = None) -> str:
        now = now or datetime.now(timezone.utc)
        cutoff = (now - timedelta(days=self.max_stale_days)).strftime("%Y-%m-%d")
        parts = [
            f"stars:{self.min_stars}..{self.max_stars}",
            "good-first-issues:>1",
            f"pushed:>{cutoff}",
            "archived:false",
        ]
        if self.language:
            parts.insert(0, f"language:{self.language}")
        if self.topic:
            parts.append(f"topic:{self.topic}")
        return " ".join(parts)

    def issue_query(self, repo_full_name: str) -> str:
        labels = ",".join(f'"{label}"' for label in self.labels)
        return (
            f"repo:{repo_full_name} is:issue is:open no:assignee label:{labels}"
        )


@dataclass
class DiscoveryResult:
    candidates: list[Candidate] = field(default_factory=list)
    queries: dict[str, str] = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)


def enrich(client: GitHubClient, repo: Repo, *, recent_days: int = 90) -> RepoSignals:
    """Measure merge throughput and hygiene. Costs up to 4 requests."""
    cutoff = (
        datetime.now(timezone.utc) - timedelta(days=recent_days)
    ).strftime("%Y-%m-%d")

    merged = unmerged = 0
    try:
        merged = client.count(f"repo:{repo.full_name} is:pr is:merged merged:>={cutoff}")
        unmerged = client.count(
            f"repo:{repo.full_name} is:pr is:closed is:unmerged closed:>={cutoff}"
        )
    except Exception:  # noqa: BLE001 - enrichment must never sink a search
        pass

    root = client.contents(repo.full_name, "", repo.default_branch)
    lowered = {name.lower() for name in root}
    has_contributing = any(name.startswith("contributing") for name in lowered)
    has_ci = False
    if ".github" in lowered:
        dot_github = {
            name.lower()
            for name in client.contents(repo.full_name, ".github", repo.default_branch)
        }
        has_contributing = has_contributing or bool(dot_github & {"contributing.md"})
        has_ci = "workflows" in dot_github
    elif {"makefile", "tox.ini", ".gitlab-ci.yml"} & lowered:
        has_ci = True  # a runnable test entry point is what we actually mean

    return RepoSignals(
        merged_recent=merged,
        closed_unmerged_recent=unmerged,
        has_contributing=has_contributing,
        has_ci=has_ci,
    )


def find_candidates(
    client: GitHubClient,
    options: FindOptions,
    now: datetime | None = None,
    enrich_fn=enrich,
) -> DiscoveryResult:
    now = now or datetime.now(timezone.utc)
    result = DiscoveryResult()

    repo_query = options.repo_query(now)
    result.queries["repositories"] = repo_query
    repos = client.search_repositories(repo_query, per_page=max(options.limit * 5, 20))

    usable: list[Repo] = []
    for repo in repos:
        if repo.archived:
            result.skipped.append(f"{repo.full_name}: archived")
            continue
        usable.append(repo)

    # Always keep the strongest repositories: reach is a decent proxy for
    # "someone will review my PR", and sorting by stars favours survivorship,
    # so we blend it with recency before truncating.
    usable.sort(
        key=lambda r: (repo_health(r).value, -(days_since(r.pushed_at, now) or 9e9)),
        reverse=True,
    )

    for repo in usable:
        if len({c.repo.full_name for c in result.candidates}) >= options.limit:
            break
        issue_query = options.issue_query(repo.full_name)
        result.queries.setdefault("issues", issue_query)
        try:
            issues = client.search_issues(issue_query, per_page=options.issues_per_repo)
        except Exception as exc:  # noqa: BLE001 - one bad repo must not stop the run
            result.skipped.append(f"{repo.full_name}: {exc}")
            continue
        issues = [issue for issue in issues if issue.repo == repo.full_name]
        if not issues:
            result.skipped.append(f"{repo.full_name}: no unassigned newcomer issues")
            continue

        signals = RepoSignals()
        if options.deep:
            signals = enrich_fn(client, repo)
        health = repo_health(repo, signals, now)

        for issue in issues:
            result.candidates.append(
                Candidate(
                    repo=repo,
                    issue=issue,
                    repo_score=health,
                    issue_score=issue_fitness(issue, options.hours, now),
                    difficulty_hours=estimate_hours_of(issue),
                    signals=signals,
                )
            )

    result.candidates.sort(key=lambda candidate: candidate.total, reverse=True)
    return result


def estimate_hours_of(issue: Issue) -> float:
    """Indirection kept so tests can reason about the public number."""
    from .scoring import estimate_hours

    return estimate_hours(issue)[0]
