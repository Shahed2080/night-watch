"""Prepare the Night Watch repository.

Creates a git repository with dulwich (a pure-Python git implementation, so
no system git is required), stages every source file and writes the initial
commit.

Usage::

    python scripts/prepare_repo.py

To publish afterwards, set ``GITHUB_TOKEN`` and run::

    python scripts/publish.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dulwich import porcelain  # noqa: E402
from dulwich.index import IndexEntry  # noqa: E402
from dulwich.objects import Blob  # noqa: E402
from dulwich.repo import Repo  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Files and folders that belong in the repository.
INCLUDE = [
    "app",
    "tests",
    "fixtures",
    "scripts",
    "Dockerfile",
    "requirements.txt",
    "run.sh",
    "deploy.sh",
    "pytest.ini",
    "README.md",
    ".gitignore",
]

EXCLUDE_DIRS = {"__pycache__", ".pytest_cache", ".venv", "venv", ".git"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".log")


def is_excluded(path: str) -> bool:
    parts = path.split(os.sep)
    if any(part in EXCLUDE_DIRS for part in parts):
        return True
    return path.endswith(EXCLUDE_SUFFIXES)


def collect_files() -> list:
    """Every file that should be tracked, relative to the repository root."""
    files = []
    for entry in INCLUDE:
        absolute = os.path.join(ROOT, entry)
        if os.path.isfile(absolute):
            if not is_excluded(entry):
                files.append(entry)
            continue
        if not os.path.isdir(absolute):
            continue
        for dirpath, dirnames, filenames in os.walk(absolute):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
            for filename in filenames:
                full = os.path.join(dirpath, filename)
                relative = os.path.relpath(full, ROOT)
                if not is_excluded(relative):
                    files.append(relative)
    return sorted(files)


def main() -> None:
    if not os.path.isdir(os.path.join(ROOT, ".git")):
        Repo.init(ROOT, default_branch=b"main")
        print("==> Initialised a git repository on branch 'main'")

    repo = Repo(ROOT)
    files = collect_files()
    print(f"==> Staging {len(files)} files")

    index = repo.open_index()
    for relative in files:
        full_path = os.path.join(ROOT, relative)
        stat = os.stat(full_path)
        with open(full_path, "rb") as handle:
            blob = handle.read()
        mode = 0o100755 if os.access(full_path, os.X_OK) else 0o100644
        blob = Blob.from_string(blob)
        sha = repo.object_store.add_object(blob)
        if sha is None:
            sha = blob.id
        index[relative.encode("utf-8")] = IndexEntry(
            ctime=(int(stat.st_ctime), 0),
            mtime=(int(stat.st_mtime), 0),
            dev=stat.st_dev,
            ino=stat.st_ino,
            mode=mode,
            uid=stat.st_uid,
            gid=stat.st_gid,
            size=stat.st_size,
            sha=sha,
        )
    index.write()

    message = (
        b"Night Watch - real-time banking fraud detection engine\n"
        b"\n"
        b"FastAPI service with deterministic natural-language rule compilation,\n"
        b"feature calculation, a seven-step banking decision pipeline, an\n"
        b"event ledger with reservations, hourly analyst capacity, account\n"
        b"freezes, and per-session ordering with idempotent replay.\n"
    )

    try:
        head_sha = repo.refs[b"refs/heads/main"]
    except KeyError:
        head_sha = None

    if head_sha is None:
        porcelain.commit(
            repo.path,
            message=message,
            author=b"Night Watch <dev@nightwatch.local>",
        )
        print("==> Created the initial commit")
    else:
        head = repo[head_sha]
        head_tree = repo[head.tree]
        changed = []
        for path, entry in index.items():
            name = path.decode("utf-8")
            existing = head_tree.get(name) if hasattr(head_tree, "get") else None
            if existing is None or existing[1] != entry.sha:
                changed.append(name)
        if not changed:
            print("==> Working tree matches HEAD, nothing to commit")
        else:
            porcelain.commit(
                repo.path,
                message=message,
                author=b"Night Watch <dev@nightwatch.local>",
            )
            print(f"==> Recorded a commit ({len(changed)} file(s) changed)")

    print("\nTracked files:")
    for relative in files:
        print("   ", relative)


if __name__ == "__main__":
    main()
