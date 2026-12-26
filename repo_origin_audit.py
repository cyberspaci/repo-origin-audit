"""Read-only audit of public GitHub repositories owned by an account."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


class AuditError(Exception):
    """A safe, user-facing audit or GitHub API error."""


_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_API_ROOT = "https://api.github.com"


def _validate_owner(owner: str) -> str:
    owner = owner.strip()
    if not _OWNER_RE.fullmatch(owner):
        raise AuditError("Owner must be a valid GitHub username (1–39 letters, digits, or hyphens).")
    return owner


def _request_page(owner: str, page: int, per_page: int, timeout: float, token: str | None, opener):
    query = urlencode({
        "type": "public",
        "per_page": per_page,
        "page": page,
        "sort": "full_name",
        "direction": "asc",
    })
    request = Request(
        f"{_API_ROOT}/users/{owner}/repos?{query}",
        headers={
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "repo-origin-audit/1.0",
            **({"Authorization": f"Bearer {token}"} if token else {}),
        },
        method="GET",
    )
    try:
        with opener(request, timeout=timeout) as response:
            raw = response.read()
    except HTTPError as exc:
        # HTTPError is also a file-like response; close it because its body is not needed.
        exc.close()
        if exc.code == 401:
            raise AuditError("GitHub rejected the token. Check GITHUB_TOKEN or run without it.") from None
        if exc.code == 404:
            raise AuditError(f"GitHub could not find the public account '{owner}'.") from None
        if exc.code in (403, 429):
            remaining = exc.headers.get("X-RateLimit-Remaining", "") if exc.headers else ""
            reset = exc.headers.get("X-RateLimit-Reset", "") if exc.headers else ""
            if remaining == "0" and reset:
                try:
                    reset_at = datetime.fromtimestamp(int(reset), timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
                    raise AuditError(f"GitHub's API rate limit is reached; try again after {reset_at}.") from None
                except (ValueError, OverflowError, OSError):
                    pass
            raise AuditError("GitHub returned 403/429. Check read access or wait for the API rate limit to reset.") from None
        raise AuditError(f"GitHub returned HTTP {exc.code} while reading public repositories.") from None
    except (URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", None)
        detail = str(reason) if reason else str(exc)
        raise AuditError(f"Could not reach GitHub's API: {detail}") from None

    try:
        payload = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise AuditError("GitHub returned an invalid JSON response.") from None
    if not isinstance(payload, list):
        raise AuditError("GitHub returned an unexpected repository-list response.")
    if any(not isinstance(item, dict) for item in payload):
        raise AuditError("GitHub returned a malformed repository entry.")
    return payload


def fetch_public_repositories(
    owner: str,
    *,
    token: str | None = None,
    timeout: float = 15.0,
    per_page: int = 100,
    opener=None,
) -> list[dict]:
    """Fetch only public repos, one bounded API page at a time.

    A token is optional and is used only as a bearer credential for GET requests.
    Private repositories are never requested.
    """
    owner = _validate_owner(owner)
    if not 1 <= per_page <= 100:
        raise AuditError("per_page must be between 1 and 100.")
    if timeout <= 0:
        raise AuditError("timeout must be greater than zero.")
    opener = opener or urlopen

    repos: list[dict] = []
    page = 1
    while True:
        batch = _request_page(owner, page, per_page, timeout, token, opener)
        repos.extend(batch)
        if len(batch) < per_page:
            break
        page += 1
    return repos


def summarize(owner: str, repos: list[dict], target: int | None = None) -> dict:
    """Return public/original/fork counts and lightweight portfolio hygiene stats."""
    owner = _validate_owner(owner)
    originals = [repo for repo in repos if not bool(repo.get("fork", False))]
    forks = len(repos) - len(originals)
    languages = Counter(repo.get("language") for repo in repos if repo.get("language"))
    result = {
        "owner": owner,
        "public_repositories": len(repos),
        "original_repositories": len(originals),
        "forks": forks,
        "archived_repositories": sum(bool(repo.get("archived", False)) for repo in repos),
        "originals_missing_description": sum(
            not bool(str(repo.get("description") or "").strip()) for repo in originals
        ),
        "languages": dict(sorted(languages.items(), key=lambda pair: (-pair[1], pair[0].lower()))),
    }
    if target is not None:
        if target < 0:
            raise AuditError("target must be zero or greater.")
        result["target_original_repositories"] = target
        result["remaining_original_repositories"] = max(0, target - len(originals))
        result["target_met"] = len(originals) >= target
    return result


def render_text(report: dict) -> str:
    lines = [
        f"Public GitHub repository audit: {report['owner']}",
        f"Public repositories: {report['public_repositories']}",
        f"Original repositories: {report['original_repositories']}",
        f"Forks: {report['forks']}",
        f"Archived repositories: {report['archived_repositories']}",
        f"Originals missing a description: {report['originals_missing_description']}",
    ]
    if report.get("languages"):
        langs = ", ".join(f"{name} ({count})" for name, count in report["languages"].items())
        lines.append(f"Languages: {langs}")
    if "target_original_repositories" in report:
        if report["target_met"]:
            lines.append(f"Original-repository target: met ({report['target_original_repositories']})")
        else:
            lines.append(
                "Original-repository target: "
                f"{report['original_repositories']}/{report['target_original_repositories']} "
                f"({report['remaining_original_repositories']} remaining)"
            )
    return "\n".join(lines)


def main(argv: list[str] | None = None, *, opener=None) -> int:
    parser = argparse.ArgumentParser(
        description="Count an account's public original repositories separately from forks. Read-only; never fetches private repos."
    )
    parser.add_argument("owner", help="GitHub username to audit")
    parser.add_argument("--target", type=int, help="optional target number of original public repositories")
    parser.add_argument("--json", action="store_true", help="print machine-readable JSON")
    parser.add_argument("--timeout", type=float, default=15.0, help="per-request timeout in seconds (default: 15)")
    args = parser.parse_args(argv)

    if args.target is not None and args.target < 0:
        parser.error("--target must be zero or greater")
    try:
        repos = fetch_public_repositories(
            args.owner,
            token=os.environ.get("GITHUB_TOKEN"),
            timeout=args.timeout,
            opener=opener,
        )
        report = summarize(args.owner, repos, args.target)
    except AuditError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(render_text(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
