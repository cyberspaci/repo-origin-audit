# Repo Origin Audit

A small, read-only Python CLI that counts an account's **public original repositories separately from forks**. It can compare the original-project count with an optional target and produce text or JSON for a report/CI job.

## Quick start

Requires Python 3.10 or newer. No third-party packages are needed.

```sh
python repo_origin_audit.py cyberspaci --target 700
python repo_origin_audit.py octocat --target 10
```

Example output:

```text
Public GitHub repository audit: octocat
Public repositories: 8
Original repositories: 6
Forks: 2
Archived repositories: 0
Originals missing a description: 1
Original-repository target: 6/10 (4 remaining)
```

The counts come from GitHub's repository metadata. A repository is treated as a fork when GitHub marks its `fork` field true; this does not try to infer originality from commit history.

## Options

- `--target N`: compare the number of original public repositories with a goal.
- `--json`: emit machine-readable JSON.
- `--timeout SECONDS`: per-request timeout, default 15.
- `GITHUB_TOKEN`: optional read-only token supplied through the environment to increase API quota. Do not paste tokens into the command or commit them.

## Privacy and API behavior

This tool calls only `GET /users/{owner}/repos` with `type=public`, paginates in batches of at most 100, and never requests private repositories or changes anything on GitHub. Without a token, GitHub applies its unauthenticated API rate limit. A token is sent only in the HTTPS Authorization header and is never printed or saved. No repository contents are downloaded.

## Run tests

```sh
python -m unittest discover -s tests -v
```

Licensed under the MIT License. See [LICENSE](LICENSE).
