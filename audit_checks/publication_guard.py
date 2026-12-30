"""Publicatieveiligheid van de Git-index of een exacte CI/release-doelcommit."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

from audit_checks.open_source_inventory import _git
from audit_checks.publication_review import Catalog, Files, check_catalog, parse_catalog

LEDGER = "docs/audit/open-source-2026-11-05/selection.json"


def _tree(repo: Path, commit: str) -> Files:
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit):
        raise ValueError("Een volledige commit-ID is verplicht.")
    if _git(repo, "cat-file", "-t", commit).strip() != b"commit":
        raise ValueError("Geen commit.")
    result = {}
    for raw in _git(repo, "ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
        if raw:
            header, name = raw.split(b"\t", 1)
            mode, _, oid = header.decode("ascii").split()
            result[name.decode("utf-8", errors="surrogateescape")] = (mode, oid)
    return result


def _index(repo: Path) -> Files:
    result = {}
    for raw in _git(repo, "ls-files", "--stage", "-z", "--full-name").split(b"\0"):
        if raw:
            header, name = raw.split(b"\t", 1)
            mode, oid, stage = header.decode("ascii").split()
            if stage != "0":
                raise ValueError("Onopgelost indexconflict.")
            result[name.decode("utf-8", errors="surrogateescape")] = (mode, oid)
    return result


def _catalog(repo: Path, files: Files) -> Catalog:
    item = files.get(LEDGER)
    if item is None or item[0] != "100644":
        raise ValueError("Register ontbreekt of is geen normaal JSON-bestand.")
    return parse_catalog(_git(repo, "cat-file", "blob", item[1]))


def _sources(repo: Path, release: str | None) -> tuple[Files, Files, set[str]]:
    if release is not None:
        return _tree(repo, release), {}, set()
    before = os.environ.get("PRE_COMMIT_FROM_REF")
    after = os.environ.get("PRE_COMMIT_TO_REF")
    if before is not None or after is not None:
        if not before or not after:
            raise ValueError("Beide CI-refs zijn verplicht.")
        empty = (
            _git(repo, "hash-object", "--no-filters", "-t", "tree", "--", os.devnull)
            .decode()
            .strip()
        )
        prior = {} if before == empty else _tree(repo, before)
        current = _tree(repo, after)
        return current, prior, set(current) - set(prior)
    current = _index(repo)
    added = {
        name.decode("utf-8", errors="surrogateescape")
        for name in _git(
            repo, "diff", "--cached", "--no-renames", "--diff-filter=A", "--name-only", "-z"
        ).split(b"\0")
        if name
    }
    # Git ondersteunt diff --cached ook vóór de eerste commit (lege voorganger).
    head = _git(repo, "log", "-1", "--format=%H", "--ignore-missing", "HEAD")
    prior = _tree(repo, head.decode("ascii").strip()) if head.strip() else {}
    return current, prior, added


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--release", metavar="COMMIT")
    args = parser.parse_args(argv)
    try:
        repo = Path(_git(args.repo, "rev-parse", "--show-toplevel").decode().strip())
        files, prior, added = _sources(repo, args.release)
        previous = _catalog(repo, prior) if LEDGER in prior else None
        errors = check_catalog(
            _catalog(repo, files), files, added, release=args.release is not None, previous=previous
        )
    except (OSError, ValueError, subprocess.TimeoutExpired):
        print(
            "publication-guard: controle mislukt; controleer index/refs en geldig register.",
            file=sys.stderr,
        )
        return 1
    if errors:
        print(f"publication-guard: {len(errors)} blokkades; eerste {min(len(errors), 20)}:")
        print("\n".join(errors[:20]))
        return 1
    scope = "releasevoorwaarden" if args.release is not None else "private ontwikkelcontrole"
    print(f"publication-guard: {scope} OK; dit is geen publicatietoestemming.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
