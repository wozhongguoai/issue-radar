"""Turn "here is an issue" into "here is the exact sequence of commands".

The detection half is a pure function over ``{path: content}`` so it can be
tested without a network, and the rendering half never invents a command it did
not find evidence for — unknown steps are marked as such instead of guessed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

from .github import GitHubClient
from .models import Issue, Repo

VENV_WIN = r".venv\Scripts\activate"
VENV_POSIX = "source .venv/bin/activate"


@dataclass
class Toolchain:
    language: str | None = None
    install: str | None = None
    test: str | None = None
    activate: str | None = None
    notes: list[str] = field(default_factory=list)
    manifests: tuple[str, ...] = ()
    test_from_ci: bool = False

    @property
    def is_known(self) -> bool:
        return bool(self.test or self.install)


def _first_line(text: str) -> str | None:
    for line in text.splitlines():
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return None


def _scan_ci(files: dict[str, str]) -> str | None:
    """Find the test command the project's own CI runs. Highest authority."""
    for path, content in files.items():
        if "/workflows/" not in ("/" + path.replace("\\", "/")):
            continue
        for raw in content.splitlines():
            line = raw.strip()
            if not line.startswith("- run:") and not line.startswith("run:"):
                continue
            command = line.split(":", 1)[1].strip().strip("'\"")
            lowered = command.lower()
            if any(
                token in lowered
                for token in ("pytest", "npm test", "npm run test", "cargo test",
                              "go test", "ctest", "tox", "nox", "mvn ", "gradlew test")
            ):
                return command
    return None


def from_files(files: dict[str, str]) -> Toolchain:
    """Detect how to install and test a project from its manifests.

    ``files`` maps repository-relative paths to their text content.
    """
    lower = {path.lower().replace("\\", "/"): content for path, content in files.items()}
    names = set(lower)

    chain = Toolchain(manifests=tuple(sorted(files)))

    # --- language + commands per ecosystem -------------------------------
    if "pyproject.toml" in names or "setup.py" in names or "requirements.txt" in names:
        chain.language = "python"
        chain.activate = f"# Windows: {VENV_WIN}\n# macOS/Linux: {VENV_POSIX}"
        if "requirements-dev.txt" in names:
            chain.install = (
                "python -m venv .venv\n"
                "python -m pip install -r requirements-dev.txt"
            )
        else:
            chain.install = 'python -m venv .venv\npython -m pip install -e ".[dev]"'
        chain.test = "python -m pytest"
        if "tox.ini" in names:
            chain.test = "python -m tox"
        if "noxfile.py" in names:
            chain.test = "python -m nox"

    elif "package.json" in names:
        chain.language = "node"
        chain.install = "npm ci"
        chain.test = "npm test"
        try:
            scripts = json.loads(lower["package.json"]).get("scripts") or {}
        except (json.JSONDecodeError, AttributeError):
            scripts = {}
        if isinstance(scripts, dict):
            if "test" not in scripts and "lint" in scripts:
                chain.test = "npm run lint"
                chain.notes.append("package.json has no test script; lint is the gate")
            if "ci" in scripts:
                chain.notes.append("`npm run ci` also exists in package.json")

    elif "cargo.toml" in names:
        chain.language = "rust"
        chain.install = "cargo build"
        chain.test = "cargo test"
        chain.notes.append("`cargo fmt` and `cargo clippy` are usually expected")

    elif "go.mod" in names:
        chain.language = "go"
        chain.install = "go mod download"
        chain.test = "go test ./..."

    elif "cmakelists.txt" in names or any(n.endswith(".cpp") for n in names):
        chain.language = "c/c++"
        chain.install = (
            "cmake -B build -DCMAKE_BUILD_TYPE=Debug\ncmake --build build"
        )
        chain.test = "ctest --test-dir build --output-on-failure"

    elif "pom.xml" in names:
        chain.language = "java"
        chain.install = "mvn -q -DskipTests package"
        chain.test = "mvn -q test"
    elif "build.gradle" in names or "build.gradle.kts" in names:
        chain.language = "java/kotlin"
        chain.install = "./gradlew build -x test"
        chain.test = "./gradlew test"

    # --- CI wins over guesses --------------------------------------------
    ci_command = _scan_ci(files)
    if ci_command:
        chain.test = ci_command
        chain.test_from_ci = True
        chain.notes.append("test command taken from the project's CI workflow")

    if chain.language is None and ci_command:
        chain.notes.append("language not detected from manifests; read CONTRIBUTING.md")
    return chain


MANIFEST_CANDIDATES = (
    "pyproject.toml",
    "setup.py",
    "requirements.txt",
    "requirements-dev.txt",
    "tox.ini",
    "noxfile.py",
    "package.json",
    "Cargo.toml",
    "go.mod",
    "CMakeLists.txt",
    "pom.xml",
    "build.gradle",
    "Makefile",
)


def detect(client: GitHubClient, repo: Repo) -> Toolchain:
    """Fetch a few manifests and a workflow file, then hand off to ``from_files``."""
    files: dict[str, str] = {}
    root = set(client.contents(repo.full_name, "", repo.default_branch))

    for name in MANIFEST_CANDIDATES:
        if name in root:
            text = client.file_text(repo.full_name, name, repo.default_branch)
            if text is not None:
                files[name] = text

    if ".github" in root:
        workflows = client.contents(repo.full_name, ".github/workflows", repo.default_branch)
        for name in workflows[:1]:
            text = client.file_text(
                repo.full_name, f".github/workflows/{name}", repo.default_branch
            )
            if text is not None:
                files[f".github/workflows/{name}"] = text

    return from_files(files)


@dataclass
class Plan:
    repo: Repo
    issue: Issue
    chain: Toolchain
    hours: float
    budget: float
    reasons: tuple[str, ...] = field(default_factory=tuple)

    def to_markdown(self) -> str:
        return render_plan(self)


def _fence(command: str) -> list[str]:
    return ["```bash", command, "```", ""]


def render_plan(plan: Plan) -> str:
    repo, issue, chain = plan.repo, plan.issue, plan.chain
    slug = repo.full_name.replace("/", "-")
    branch = f"fix/{issue.number}-short-description"

    out: list[str] = []
    out.append(f"# Contribution plan — {issue.ref}")
    out.append("")
    out.append(f"- **Issue:** [{issue.title}]({issue.url})")
    out.append(f"- **Repository:** [{repo.full_name}]({repo.html_url}) — {repo.stars} stars, {repo.language or 'unknown language'}")
    out.append(f"- **Estimated effort:** ~{plan.hours:g}h (your budget: {plan.budget:g}h)")
    out.append(f"- **Detected stack:** {chain.language or 'unknown'}")
    out.append("")
    if plan.reasons:
        out.append("Why this is a reasonable pick:")
        for reason in plan.reasons:
            out.append(f"- {reason}")
        out.append("")

    out.append("## 1. Claim the issue in public")
    out.append("")
    out.append("Comment before you write code. It costs 30 seconds and prevents two people")
    out.append("doing the same work. Edit it so it is true for you:")
    out.append("")
    out.append("```markdown")
    out.append(
        f"Hi! I'd like to work on this. My plan is to {_suggest_action(issue)}. "
        f"I'll open a draft PR within a few days — if someone is already on it, "
        f"please just say so and I'll pick another issue."
    )
    out.append("```")
    out.append("")

    out.append("## 2. Fork, clone, branch")
    out.append("")
    out.extend(
        _fence(
            f"# fork it on GitHub first, then:\n"
            f"git clone https://github.com/<your-name>/{repo.full_name.split('/')[-1]}.git\n"
            f"cd {repo.full_name.split('/')[-1]}\n"
            f"git remote add upstream {repo.html_url}.git\n"
            f"git switch -c {branch}"
        )
    )

    out.append("## 3. Set up a working environment")
    out.append("")
    if chain.install:
        out.extend(_fence(chain.install))
        if chain.activate:
            out.append("Activate the environment before anything else:")
            out.append("")
            out.extend(_fence(chain.activate))
    else:
        out.append("No manifest detected — read `CONTRIBUTING.md` for the setup steps.")
        out.append("")

    out.append("## 4. Prove the baseline works before you change anything")
    out.append("")
    if chain.test:
        source = " (command copied from CI)" if chain.test_from_ci else ""
        out.append(f"Run the current test suite{source}. If it is red now, say so in the issue")
        out.append("instead of trying to fix it silently:")
        out.append("")
        out.extend(_fence(chain.test))
    else:
        out.append("No test command found. Ask in the issue how the maintainers verify changes;")
        out.append("that question alone is a useful contribution.")
        out.append("")

    out.append("## 5. Make the change small")
    out.append("")
    out.append("- Touch as few files as possible. Reviewers judge scope before correctness.")
    out.append("- Do **not** reformat unrelated code, bump dependencies, or fix typos you")
    out.append("  were not asked about — split those into their own PR.")
    out.append("- If the fix needs a design decision, ask in the issue *before* coding.")
    out.append("")

    out.append("## 6. Verify, then open a draft PR early")
    out.append("")
    if chain.test:
        out.extend(_fence(chain.test))
    out.append("Open the PR while it is still rough, marked as draft. Feedback early is cheap.")
    out.append("")

    out.append("## 7. Commit and push")
    out.append("")
    out.extend(
        _fence(
            f"git add -A\n"
            f'git commit -m "fix: <what changed and why, one line>"\n'
            f"git push -u origin {branch}"
        )
    )
    out.append("Look at recent commits in the repository first — follow their style, not yours.")
    out.append("")

    out.append("## 8. PR checklist")
    out.append("")
    out.append("- [ ] Title states the outcome, not the file you edited")
    out.append("- [ ] Body links the issue with `Fixes #<number>`")
    out.append("- [ ] Tests added or explicitly explained as not applicable")
    out.append("- [ ] CI is green before you ask for review")
    out.append("- [ ] One logical change; unrelated cleanups removed")
    out.append("")

    if chain.notes:
        out.append("## Notes detected from this repository")
        out.append("")
        for note in chain.notes:
            out.append(f"- {note}")
        out.append("")

    if not chain.is_known:
        out.append("> Warning: no install/test command was detected. Read the repository's")
        out.append("> `CONTRIBUTING.md` before investing hours in this issue.")
        out.append("")

    out.append("---")
    out.append(
        "Generated by [issue-radar](https://github.com/wozhongguoai/issue-radar). "
        f"Repository archive name if you need it: `{slug}`."
    )
    out.append("")
    return "\n".join(out)


def _suggest_action(issue: Issue) -> str:
    """A concrete verb phrase, so the claim comment is not generic filler."""
    title = issue.title.strip().rstrip(".!")
    if not title:
        return "investigate and propose a fix"
    lowered = title.lower()
    if lowered.startswith(("add ", "support ", "implement ")):
        return f"start with the smallest working version of “{title}”"
    if lowered.startswith(("fix ", "bug", "crash", "error")):
        return f"first reproduce “{title}”, then fix it"
    return f"investigate “{title}” and propose a fix"
