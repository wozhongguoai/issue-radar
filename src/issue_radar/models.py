"""Plain data containers shared across the package.

Everything here is inert: no network, no I/O. Keeping these dumb makes the
scoring layer trivially testable.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Repo:
    """A GitHub repository, reduced to the fields we actually score."""

    full_name: str
    stars: int
    pushed_at: str
    open_issues: int
    language: str | None = None
    description: str = ""
    license_spdx: str | None = None
    archived: bool = False
    default_branch: str = "main"
    topics: tuple[str, ...] = ()
    html_url: str = ""

    @classmethod
    def from_api(cls, payload: dict) -> "Repo":
        lic = payload.get("license") or {}
        return cls(
            full_name=payload["full_name"],
            stars=int(payload.get("stargazers_count") or 0),
            pushed_at=str(payload.get("pushed_at") or ""),
            open_issues=int(payload.get("open_issues_count") or 0),
            language=payload.get("language"),
            description=payload.get("description") or "",
            license_spdx=lic.get("spdx_id"),
            archived=bool(payload.get("archived")),
            default_branch=payload.get("default_branch") or "main",
            topics=tuple(payload.get("topics") or ()),
            html_url=payload.get("html_url") or "",
        )


@dataclass(frozen=True)
class Issue:
    """An open issue on a repository."""

    repo: str
    number: int
    title: str
    url: str
    body: str = ""
    labels: tuple[str, ...] = ()
    comments: int = 0
    created_at: str = ""
    updated_at: str = ""

    @classmethod
    def from_api(cls, payload: dict) -> "Issue":
        repo = (payload.get("repository_url") or "").replace(
            "https://api.github.com/repos/", ""
        )
        return cls(
            repo=repo,
            number=int(payload["number"]),
            title=payload.get("title") or "",
            url=payload.get("html_url") or "",
            body=payload.get("body") or "",
            labels=tuple(
                (lab.get("name") if isinstance(lab, dict) else str(lab))
                for lab in (payload.get("labels") or ())
            ),
            comments=int(payload.get("comments") or 0),
            created_at=str(payload.get("created_at") or ""),
            updated_at=str(payload.get("updated_at") or ""),
        )

    @property
    def ref(self) -> str:
        """``owner/repo#123`` — the form humans paste into chat."""
        return f"{self.repo}#{self.number}"


@dataclass(frozen=True)
class RepoSignals:
    """Extra signals that cost requests, so they are optional."""

    merged_recent: int = 0
    closed_unmerged_recent: int = 0
    has_contributing: bool = False
    has_ci: bool = False

    @property
    def is_friendly(self) -> bool:
        return self.has_contributing and self.has_ci


@dataclass(frozen=True)
class Score:
    """A score plus the reasons behind it.

    ``reasons`` is not decoration: an unexplained ranking is untrustworthy, and
    the CLI prints these so a human can disagree with the math.
    """

    value: float
    reasons: tuple[str, ...] = ()

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return f"{self.value:.0f}"


@dataclass(frozen=True)
class Candidate:
    repo: Repo
    issue: Issue
    repo_score: Score
    issue_score: Score
    difficulty_hours: float
    signals: RepoSignals = field(default_factory=RepoSignals)

    @property
    def total(self) -> float:
        """Weighted blend, mildly penalising tasks bigger than the budget.

        Repo quality keeps winning from dominating; a friendly repo with a
        slightly harder issue still beats a hostile repo with a trivial one.
        """
        base = self.repo_score.value * 0.55 + self.issue_score.value * 0.45
        return round(base, 1)

    @property
    def ref(self) -> str:
        return self.issue.ref
