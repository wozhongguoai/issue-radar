# Contributing

Thanks for taking a look. This project is small on purpose, so every change is easy to review
if we agree on the shape first.

## Setup

```bash
git clone https://github.com/wozhongguoai/issue-radar.git
cd issue-radar
python -m pip install -e .
python -m unittest discover -s tests -t .    # 52 tests, no network needed
```

Tests use the standard library `unittest` and an injected fake HTTP transport. If a test needs
the network, it is a bug.

On Windows, use `py` if plain `python` is an isolated or bundled interpreter:

```powershell
py -m unittest discover -s tests -t .
```

## Where things live

| Path | What it is |
|------|------------|
| `src/issue_radar/scoring.py` | pure functions: repo health, effort estimate, fit. The place for new heuristics. |
| `src/issue_radar/discovery.py` | what queries we send to GitHub and how candidates are assembled |
| `src/issue_radar/plan.py` | toolchain detection + the step-by-step plan |
| `src/issue_radar/github.py` | REST access, cache integration, typed errors |
| `src/issue_radar/cli.py` | argument parsing and exit codes |
| `tests/` | mirrors the modules above |

## Adding a scoring rule

1. Change the pure function in `scoring.py`.
2. Add a **reason string** for every point you add or remove. Unlabelled points are not mergeable —
   the whole premise is that a human can disagree with the number.
3. Add or adjust a test in `tests/test_scoring.py` that pins both directions (the rule fires and
   it does not fire).
4. If you rebalance weights, say why in the PR body and update the table in `README.md`.

## Style

- Standard library only. Adding a runtime dependency needs a strong reason; the answer is
  usually no.
- Type hints on public functions, `from __future__ import annotations` at the top.
- Comments explain *why*, never *what*.
- Keep commits focused. `fix:`, `feat:`, `docs:`, `test:`, `chore:` prefixes are welcome but
  not enforced.

## Exit codes

Please keep these stable — scripts depend on them:

| Code | Meaning |
|------|---------|
| 0 | success |
| 1 | generic GitHub/API error |
| 3 | rate limited |
| 4 | `--offline` and the answer is not cached |
| 5 | repository or issue not found |

## Pull requests

- Link the issue (`Fixes #123`) when there is one.
- Run the tests and paste the command you ran.
- Open the PR as a draft if you want early feedback — that is encouraged, not penalised.
- If a review asks for a design change, push a follow-up commit rather than force-pushing until
  the conversation settles.
