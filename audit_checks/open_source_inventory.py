"""Interne Git-metadata-inventaris; geen inhoudsscan, export of publicatievrijgave."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter
from pathlib import Path, PurePosixPath
from typing import Any

POLICY_VERSION = 1
PRIVATE_ROOTS = (
    ".claude",
    ".codex",
    ".idea",
    ".vscode",
    "secrets",
    "notes-private",
    "backups",
    "media",
    "audit_results",
    "artifacts",
    "docs/juridisch",
    "docs/mockups",
    "docs/audit",
    "docs/plans",
    "docs/commitplan",
    "docs/archive",
    "scripts/bakteamrood",
    "tests-browser/.auth",
    "tests-browser/.visual-auth",
)
PRIVATE_NAMES = frozenset({"AGENTS.md", "CLAUDE.md", ".sops.yaml", ".dmypy.json"})
PRIVATE_SUFFIXES = (".sqlite", ".sqlite3", ".db", ".dump", ".pem", ".key", ".p12", ".pfx", ".sops")
SOURCE_SUFFIXES = frozenset({".py", ".pyi", ".js", ".ts", ".css", ".html"})
ASSET_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".svg", ".ico", ".ttf", ".woff", ".woff2", ".pdf"}
)


def _under(path: str, roots: tuple[str, ...]) -> bool:
    return any(path == root or path.startswith(root + "/") for root in roots)


def _unsafe(path: str) -> bool:
    return (
        not path
        or path.startswith("/")
        or "\\" in path
        or any(part in {"", ".", ".."} for part in path.split("/"))
        or any(ord(char) < 32 or ord(char) == 127 or 0xD800 <= ord(char) <= 0xDFFF for char in path)
    )


def classify(path: str, mode: str) -> tuple[str, str]:
    """Conservatieve padtriage; ook broncode krijgt nooit automatisch goedkeuring."""
    if mode not in {"100644", "100755"}:
        return "exclude", "nonregular"
    if _unsafe(path):
        return "exclude", "unsafe-path"
    name = PurePosixPath(path).name
    if _under(path, PRIVATE_ROOTS) or name in PRIVATE_NAMES:
        return "exclude", "internal"
    if name.endswith(PRIVATE_SUFFIXES) or (
        (name == ".env" or name.startswith(".env.")) and name != ".env.example"
    ):
        return "exclude", "credentials-runtime"
    parts = PurePosixPath(path).parts
    suffix = PurePosixPath(path).suffix.lower()
    if any(part in {"migrations", "fixtures", "data"} for part in parts):
        return "review", "data-migrations"
    if suffix in ASSET_SUFFIXES or "vendor" in parts:
        return "review", "assets"
    if path.startswith("docs/") or suffix in {".md", ".rst", ".txt"}:
        return "review", "documentation"
    if _under(path, ("scripts", ".github", "bakery_backoffice/settings")) or (
        "/" not in path or name.startswith("Dockerfile")
    ):
        return "review", "build-configuration"
    if suffix in SOURCE_SUFFIXES:
        return "review", "source"
    return "review", "other"


def _git(repo: Path, *args: str) -> bytes:
    result = subprocess.run(  # noqa: S603 - metadata-only git, geen shell
        ["git", "--no-replace-objects", "-C", str(repo), *args],  # noqa: S607 - lokale git
        capture_output=True,
        check=False,
        timeout=30,
        env={
            **os.environ,
            "GIT_NO_LAZY_FETCH": "1",
            "GIT_ALLOW_PROTOCOL": "",
            "GIT_TERMINAL_PROMPT": "0",
        },
    )
    if result.returncode:
        raise ValueError("Git-metadata kon niet worden gelezen.")
    return result.stdout


def _entry(raw: bytes) -> dict[str, Any]:
    metadata, path_bytes = raw.split(b"\t", 1)
    mode, kind, oid, size = metadata.decode("ascii").split()
    path = path_bytes.decode("utf-8", errors="surrogateescape")
    status, group = classify(path, mode)
    if kind not in {"blob", "commit"}:
        raise ValueError("Onverwacht Git-objecttype.")
    return {
        "path": path,
        "object_id": oid,
        "kind": kind,
        "mode": mode,
        "bytes": None if size == "-" else int(size),
        "status": status,
        "group": group,
    }


def build_inventory(repo: Path, commit: str) -> dict[str, Any]:
    """Lees alleen de gekozen commit-tree; geen werkmap, blobinhoud of eerdere commits."""
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ValueError("Gebruik een volledige commit-ID, geen branch of korte hash.")
    if _git(repo, "cat-file", "-t", commit).strip() != b"commit":
        raise ValueError("De bron moet een commit zijn.")
    tree = _git(repo, "rev-parse", commit + "^{tree}").decode("ascii").strip()
    raw = _git(repo, "ls-tree", "-r", "-z", "-l", "--full-tree", commit)
    entries = sorted(
        (_entry(item) for item in raw.split(b"\0") if item), key=lambda item: item["path"]
    )
    return {
        "schema_version": 1,
        "policy_version": POLICY_VERSION,
        "tool_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "source_commit": commit,
        "source_tree": tree,
        "publishable": False,
        "scope": "Internal path triage only; no content, history, rights or secret clearance.",
        "summary": {
            "files": len(entries),
            "bytes": sum(item["bytes"] or 0 for item in entries),
            "statuses": dict(Counter(item["status"] for item in entries)),
            "groups": dict(Counter(item["group"] for item in entries)),
            "modes": dict(Counter(item["mode"] for item in entries)),
        },
        "entries": entries,
    }


def render_inventory(inventory: dict[str, Any]) -> str:
    """JSON-escape ook ongewone paden en vermijd tijd-/werkmapafhankelijke metadata."""
    return json.dumps(inventory, sort_keys=True, ensure_ascii=True, indent=2) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        inventory = build_inventory(args.repo, args.commit)
        payload = render_inventory(inventory)
        # O_EXCL weigert ook bestaande symlinks; geen overschrijving van lokale data.
        descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        print(
            "Inventaris mislukt: controleer commit, repository en nieuw uitvoerpad.",
            file=sys.stderr,
        )
        return 1
    summary = inventory["summary"]
    print(
        f"files={summary['files']} statuses={json.dumps(summary['statuses'], sort_keys=True)} publishable=false"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
