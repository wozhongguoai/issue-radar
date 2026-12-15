# Changelog

All notable changes to this project are documented here. Format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/); versioning follows
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.1.0] — 2026-12-15

### Added

- `issue-radar find` — repository-first discovery: finds live, newcomer-friendly repositories
  with the `good-first-issues:>N` qualifier before pulling unassigned issues from them.
- Explainable scoring: repository health (momentum, reach, responsiveness, friendliness, queue
  health) and issue fit (budget fit, clarity, competition, freshness), every score with reasons.
- `issue-radar plan owner/repo#N` — detects the toolchain from manifests and CI and renders a
  step-by-step contribution plan, including a draft claim comment.
- `issue-radar cache` — JSON cache with TTL + ETag revalidation, to survive the unauthenticated
  GitHub quota; `--offline` mode.
- Typed errors with stable exit codes: rate limit (3), offline miss (4), not found (5).
- Offline unit test suite (std-lib `unittest`, injected fake transport).
