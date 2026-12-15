# Security

## Reporting

Please do not open a public issue for a vulnerability. Use GitHub's **private vulnerability
reporting** (Security → Report a vulnerability) on this repository. If that is unavailable,
open a minimal issue saying only "security report requested" and a maintainer will make contact.

Expect an acknowledgement within a few days. This is a volunteer project.

## Scope notes

`issue-radar` is a local command-line tool. It:

- reads `GITHUB_TOKEN` / `GH_TOKEN` from the environment or `--token`, and never prints or
  writes the value anywhere;
- stores GitHub API responses (public repository data) in a local JSON cache
  (`%LOCALAPPDATA%\issue-radar\cache.json` on Windows, `~/.cache/issue-radar/cache.json`
  elsewhere) — the cache does not contain your token;
- talks only to `api.github.com`;
- does not execute anything it reads from a repository. Commands in a generated plan are
  printed for a human to run, never run automatically.

Vulnerabilities of interest: token leakage in logs or error messages, cache files containing
secrets, command injection into the generated plan text, or anything that would let a
malicious repository description alter behaviour beyond rendering.
