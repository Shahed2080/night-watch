"""Publish the Night Watch repository to GitHub.

Creates the repository (if it does not exist), then pushes the ``main``
branch.  Uses the GitHub REST API plus dulwich so no system git is needed.

Usage::

    export GITHUB_TOKEN=ghp_xxxxxxxx
    export GITHUB_OWNER=your-username
    python scripts/publish.py

Environment variables
---------------------
``GITHUB_TOKEN``  - a personal access token with ``repo`` scope (required)
``GITHUB_OWNER`` - the account or organisation to publish under
``GITHUB_REPO``  - the repository name (defaults to ``night-watch``)
``GITHUB_PRIVATE`` - set to ``1`` to create a private repository
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dulwich import porcelain  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
API = "https://api.github.com"


def api_request(method: str, path: str, token: str, payload=None):
    """Call the GitHub API and return the decoded JSON response."""
    url = f"{API}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Authorization", f"Bearer {token}")
    request.add_header("Accept", "application/vnd.github+json")
    request.add_header("X-GitHub-Api-Version", "2022-11-28")
    request.add_header("User-Agent", "night-watch-publisher")
    if data is not None:
        request.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8")
            return response.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8")
        try:
            return error.code, json.loads(body)
        except json.JSONDecodeError:
            return error.code, {"message": body}


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    owner = os.environ.get("GITHUB_OWNER", "").strip()
    name = os.environ.get("GITHUB_REPO", "night-watch").strip()
    private = os.environ.get("GITHUB_PRIVATE", "").strip() not in ("", "0", "false")

    if not token:
        print(
            "GITHUB_TOKEN is not set.\n"
            "Create a personal access token at https://github.com/settings/tokens\n"
            "with the 'repo' scope, then run:\n"
            "  export GITHUB_TOKEN=ghp_xxx\n"
            "  export GITHUB_OWNER=<your-username>\n"
            "  python scripts/publish.py"
        )
        return 1
    if not owner:
        print("GITHUB_OWNER is not set (your GitHub username or organisation).")
        return 1

    # ---- create the repository -----------------------------------------
    status, body = api_request(
        "GET", f"/repos/{owner}/{name}", token
    )
    if status == 200:
        print(f"==> Repository {owner}/{name} already exists")
    else:
        status, body = api_request(
            "POST",
            "/user/repos",
            token,
            {
                "name": name,
                "description": (
                    "Night Watch - real-time banking fraud detection and "
                    "transaction decision engine"
                ),
                "private": private,
                "auto_init": False,
            },
        )
        if status not in (201, 200):
            print(f"!! Could not create the repository: {status} {body}")
            return 1
        print(f"==> Created repository {owner}/{name}")

    # ---- push the branch -------------------------------------------------
    remote = f"https://{token}@github.com/{owner}/{name}.git"
    print(f"==> Pushing main to {owner}/{name}")
    try:
        result = porcelain.push(
            remote.encode("utf-8"),
            b"refs/heads/main",
            b"refs/heads/main",
            errstream=sys.stderr,
        )
    except Exception as error:  # noqa: BLE001 - report and continue
        print(f"!! Push failed: {error}")
        return 1

    if result:
        print(f"==> Pushed: {result}")
    print(f"\n==> Done: https://github.com/{owner}/{name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
