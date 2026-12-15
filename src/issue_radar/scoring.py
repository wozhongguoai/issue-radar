"""Scoring: turn a repository and an issue into a comparable number.

Two questions matter to someone picking up their first contribution:

1. Will anyone answer me?  -> ``repo_health``
2. Can I finish this in the time I have? -> ``estimate_hours`` / ``issue_fitness``

Every score returns its reasons. A ranking you cannot interrogate is just a
vibes machine, and this project would rather be wrong out loud.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timezone

from .models import Issue, Repo, RepoSignals, Score

# ---------------------------------------------------------------------------
# time helpers
# ---------------------------------------------------------------------------


def parse_iso(value: str) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def days_since(value: str, now: datetime | None = None) -> float | None:
    stamp = parse_iso(value)
    if stamp is None:
        return None
    reference = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return (reference - stamp).total_seconds() / 86400.0


# ---------------------------------------------------------------------------
# repository health
# ---------------------------------------------------------------------------

EASY_LABELS = {
    "good first issue",
    "good-first-issue",
    "first timers only",
    "first-timers-only",
    "beginner",
    "beginner friendly",
    "easy",
    "e-easy",
    "starter",
    "documentation",
    "docs",
}
HARD_LABELS = {"hard", "complex", "difficulty: hard", "advanced", "expert"}

TRIVIAL_WORDS = (
    "typo",
    "readme",
    "docstring",
    "documentation",
    "docs",
    "comment",
    "rename",
    "dead link",
    "broken link",
    "changelog",
    "translation",
    "lint",
)
HEAVY_WORDS = (
    "crash",
    "regression",
    "race condition",
    "deadlock",
    "memory leak",
    "segfault",
    "performance",
    "refactor",
    "redesign",
    "migration",
    "security",
    "architecture",
)
CLARITY_MARKERS = (
    "steps to reproduce",
    "to reproduce",
    "expected",
    "actual",
    "environment",
    "traceback",
    "```",
    "version",
)


def repo_health(
    repo: Repo,
    signals: RepoSignals | None = None,
    now: datetime | None = None,
) -> Score:
    """0-100 score for "will a maintainer actually engage with me?".

    Five dimensions, weighted so that momentum and responsiveness dominate:
    a famous but abandoned repository is a trap for newcomers.
    """
    signals = signals or RepoSignals()
    reasons: list[str] = []
    total = 0.0

    # 1. momentum (30) - is the project alive right now?
    age = days_since(repo.pushed_at, now)
    if age is None:
        momentum = 5.0
        reasons.append("last push date unknown")
    elif age <= 7:
        momentum = 30.0
        reasons.append("pushed within the last week")
    elif age <= 30:
        momentum = 25.0
        reasons.append("pushed this month")
    elif age <= 90:
        momentum = 16.0
        reasons.append("last push 1-3 months ago")
    elif age <= 180:
        momentum = 8.0
        reasons.append("last push 3-6 months ago")
    else:
        momentum = 1.0
        reasons.append("stale: no push for 6+ months")
    total += momentum

    # 2. reach (20) - log scale, because 90k stars is not 90x better than 1k
    reach = min(20.0, 4.0 * math.log10(max(repo.stars, 1) + 10))
    total += reach
    reasons.append(f"{repo.stars} stars")

    # 3. responsiveness (25) - merged PR throughput when we measured it
    if signals.merged_recent or signals.closed_unmerged_recent:
        merged = signals.merged_recent
        closed = merged + signals.closed_unmerged_recent
        ratio = merged / closed if closed else 0.0
        throughput = min(15.0, 3.0 * merged)
        ratio_points = 10.0 * ratio
        total += throughput + ratio_points
        reasons.append(
            f"{merged} merged PRs recently, {ratio:.0%} of closed PRs got merged"
        )
    else:
        total += 10.0  # neutral: unmeasured is not the same as bad
        reasons.append("responsiveness not measured (use --deep)")

    # 4. newcomer friendliness (15) - observable hygiene
    friendliness = 0.0
    if repo.license_spdx and repo.license_spdx not in ("NOASSERTION", "NONE"):
        friendliness += 5.0
    else:
        reasons.append("no clear license")
    if signals.has_contributing:
        friendliness += 5.0
    if signals.has_ci:
        friendliness += 5.0
    total += friendliness
    if signals.is_friendly:
        reasons.append("has CONTRIBUTING and CI")

    # 5. queue health (10) - a wall of 10k open issues means nobody triages
    if repo.open_issues == 0:
        total += 3.0
        reasons.append("no open issues (quiet project)")
    elif repo.open_issues <= 400:
        total += 10.0
    elif repo.open_issues <= 3000:
        total += 6.0
    else:
        total += 2.0
        reasons.append(f"{repo.open_issues} open issues — likely no triage")

    if repo.archived:
        total = min(total, 15.0)
        reasons.insert(0, "ARCHIVED — read-only, contributions rejected")

    return Score(round(min(total, 100.0), 1), tuple(reasons))


# ---------------------------------------------------------------------------
# issue difficulty
# ---------------------------------------------------------------------------


def estimate_hours(issue: Issue) -> tuple[float, tuple[str, ...]]:
    """Rough effort estimate in hours, with the reasoning that produced it.

    This is a heuristic and says so. It is still far better than the label
    alone, which is what everyone uses today.
    """
    hours = 2.0
    reasons: list[str] = []
    haystack = f"{issue.title}\n{issue.body}".lower()
    labels = {lab.lower() for lab in issue.labels}

    if labels & EASY_LABELS:
        hours *= 0.7
        reasons.append("labelled newcomer-friendly")
    if labels & HARD_LABELS:
        hours *= 2.5
        reasons.append("labelled hard")

    if any(word in haystack for word in TRIVIAL_WORDS):
        hours *= 0.75
        reasons.append("wording suggests docs/typo level work")
    if any(word in haystack for word in HEAVY_WORDS):
        hours *= 1.8
        reasons.append("wording touches crash/perf/architecture territory")

    # A one-line report is not an easy task, it is an under-specified one.
    if len(issue.body.strip()) < 120:
        hours *= 1.25
        reasons.append("thin description, expect to investigate")
    elif len(issue.body.strip()) > 1500:
        hours *= 1.15
        reasons.append("long description, many constraints")

    mentioned = set(re.findall(r"\b[\w./-]+\.(?:py|js|ts|go|rs|c|cc|cpp|h|java|rb|md)\b", haystack))
    if len(mentioned) >= 3:
        hours += 0.5
        reasons.append(f"mentions {len(mentioned)} files")

    if issue.comments >= 8:
        hours += 0.5
        reasons.append("busy thread, requirements may be contested")

    return round(min(max(hours, 0.5), 12.0), 1), tuple(reasons)


def issue_fitness(
    issue: Issue,
    budget_hours: float,
    now: datetime | None = None,
) -> Score:
    """0-100 for "is this a good pick for me, right now?"."""
    reasons: list[str] = []
    hours, why = estimate_hours(issue)
    reasons.extend(why)

    # Fit against the time the person actually has.
    if hours <= budget_hours * 0.5:
        fit = 34.0
        reasons.append(f"~{hours}h vs your {budget_hours:g}h budget — comfortable")
    elif hours <= budget_hours:
        fit = 26.0
        reasons.append(f"~{hours}h fits your {budget_hours:g}h budget")
    elif hours <= budget_hours * 2:
        fit = 10.0
        reasons.append(f"~{hours}h is a stretch for {budget_hours:g}h")
    else:
        fit = 0.0
        reasons.append(f"~{hours}h is far beyond {budget_hours:g}h — skip")

    # Clarity: can a stranger understand what "done" means?
    body = issue.body.lower()
    markers = sum(1 for marker in CLARITY_MARKERS if marker in body)
    clarity = min(24.0, 4.0 + 4.0 * markers)
    if markers >= 3:
        reasons.append("description includes repro/expected/actual style detail")
    elif markers == 0:
        reasons.append("no repro or acceptance criteria in the description")

    # Competition: lots of comments = either help or a claim already.
    competition = 22.0
    if issue.comments >= 12:
        competition = 8.0
        reasons.append("hot thread, someone may already be on it")
    elif issue.comments >= 5:
        competition = 16.0

    # Freshness: a just-filed issue is easier to land than a 3-year-old one.
    age = days_since(issue.updated_at or issue.created_at, now)
    if age is None:
        freshness = 12.0
    elif age <= 14:
        freshness = 20.0
        reasons.append("recently active")
    elif age <= 90:
        freshness = 16.0
    elif age <= 365:
        freshness = 8.0
    else:
        freshness = 2.0
        reasons.append("untouched for over a year")

    total = fit + clarity + competition + freshness
    return Score(round(min(total, 100.0), 1), tuple(reasons))
