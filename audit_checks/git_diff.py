"""Diff voor lokale hooks en CI: staged, of een expliciet gecontroleerd bereik."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def get_diff(*args: str, cwd: Path | None = None) -> str:
    """Lees de aangeleverde refs, nooit stil een lege diff bij een fout."""
    before = os.environ.get("PRE_COMMIT_FROM_REF", "")
    after = os.environ.get("PRE_COMMIT_TO_REF", "")
    if bool(before) != bool(after):
        raise ValueError("Beide PRE_COMMIT diff-refs zijn verplicht.")
    if before:
        # Refs mogen nooit als git-optie geinterpreteerd worden.
        for ref in (before, after):
            if ref.startswith("-"):
                raise ValueError("Ongeldige diff-ref.")
            subprocess.run(  # noqa: S603
                ["git", "cat-file", "-e", ref],  # noqa: S607
                cwd=cwd,
                check=True,
                capture_output=True,
            )
        selection = [before, after]
    else:
        selection = ["--cached"]
    result = subprocess.run(  # noqa: S603 - argumentlijst, geen shell
        ["git", "diff", *selection, *args],  # noqa: S607
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def main() -> int:
    try:
        sys.stdout.write(get_diff(*sys.argv[1:]))
    except (ValueError, subprocess.CalledProcessError) as exc:
        print(f"Diff-controle mislukt: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
