"""Markdown rendering.

Output is Markdown on purpose: it survives a terminal, a file, a GitHub comment
and an LLM prompt without a second formatter.
"""

from __future__ import annotations

from datetime import datetime, timezone

from .discovery import DiscoveryResult, FindOptions
from .github import GitHubClient, describe_rate_limit
from .models import Candidate


def _cell(text: str, limit: int = 60) -> str:
    """Make arbitrary issue titles safe inside a Markdown table."""
    flat = " ".join(text.split()).replace("|", "\\|")
    if len(flat) > limit:
        flat = flat[: limit - 1].rstrip() + "…"
    return flat


def _stars(count: int) -> str:
    if count >= 10_000:
        return f"{count / 1000:.0f}k"
    if count >= 1000:
        return f"{count / 1000:.1f}k"
    return str(count)


def render_report(
    result: DiscoveryResult,
    options: FindOptions,
    client: GitHubClient | None = None,
    now: datetime | None = None,
) -> str:
    now = now or datetime.now(timezone.utc)
    out: list[str] = []
    out.append("# issue-radar report")
    out.append("")
    out.append(f"Generated {now.strftime('%Y-%m-%d %H:%M UTC')} · budget {options.hours:g}h per issue")
    if options.language:
        out.append(f"Language filter: `{options.language}`")
    out.append("")

    if not result.candidates:
        out.append("No candidates matched. Loosen the filters with `--min-stars` or `--hours`,")
        out.append("or try `--topic` to aim at a niche.")
        out.append("")
        return "\n".join(out)

    out.append("| # | Repository | Issue | Est. | Repo | Fit | Total |")
    out.append("|---|------------|-------|------|------|-----|-------|")
    for index, candidate in enumerate(result.candidates, start=1):
        out.append(
            "| {n} | [{repo}]({url}) | [{title}]({issue_url}) | {hours:g}h | {repo_score:g} "
            "| {issue_score:g} | **{total:g}** |".format(
                n=index,
                repo=candidate.repo.full_name,
                url=candidate.repo.html_url,
                title=_cell(candidate.issue.title),
                issue_url=candidate.issue.url,
                hours=candidate.difficulty_hours,
                repo_score=candidate.repo_score.value,
                issue_score=candidate.issue_score.value,
                total=candidate.total,
            )
        )
    out.append("")

    out.append("## Why these")
    out.append("")
    for index, candidate in enumerate(result.candidates, start=1):
        out.append(f"### {index}. {candidate.ref} — {_cell(candidate.issue.title, 90)}")
        out.append("")
        out.append(
            f"[{candidate.repo.full_name}]({candidate.repo.html_url}) · "
            f"{_stars(candidate.repo.stars)} stars · "
            f"{len(candidate.issue.labels)} labels · "
            f"{candidate.issue.comments} comments"
        )
        out.append("")
        out.append(f"- Repository score **{candidate.repo_score.value:g}/100**")
        for reason in candidate.repo_score.reasons:
            out.append(f"  - {reason}")
        out.append(f"- Fit score **{candidate.issue_score.value:g}/100** (~{candidate.difficulty_hours:g}h)")
        for reason in candidate.issue_score.reasons:
            out.append(f"  - {reason}")
        out.append("")
        out.append(
            f"Next: `issue-radar plan {candidate.ref}` for a step-by-step plan."
        )
        out.append("")

    out.append("## Queries used")
    out.append("")
    for label, query in result.queries.items():
        out.append(f"- **{label}:** `{query}`")
    out.append("")
    if result.skipped:
        out.append("<details><summary>Skipped repositories</summary>")
        out.append("")
        for line in result.skipped:
            out.append(f"- {line}")
        out.append("")
        out.append("</details>")
        out.append("")

    if client is not None:
        out.append(f"_API quota: {describe_rate_limit(client)}_")
        out.append("")
    return "\n".join(out)


def render_shortlist(candidates: list[Candidate]) -> str:
    """Compact one-line-per-candidate view for piping into other tools."""
    lines = []
    for candidate in candidates:
        lines.append(
            f"{candidate.total:5.1f}  {candidate.difficulty_hours:4.1f}h  "
            f"{candidate.ref:<42}  {_cell(candidate.issue.title, 70)}"
        )
    return "\n".join(lines)
