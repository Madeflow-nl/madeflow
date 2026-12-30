"""Interne export van beoordeelde bestanden uit één vastgelegde commit; geen publicatie."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from audit_checks.open_source_inventory import _git, classify
from audit_checks.publication_guard import _catalog, _tree
from audit_checks.publication_review import Files, check_catalog

MANIFEST = "EXPORT_MANIFEST.json"


class ExportBlocked(ValueError):
    """De releasegate vond blokkades; er is niets geschreven."""

    def __init__(self, count: int) -> None:
        super().__init__(f"{count} blokkades")
        self.count = count


def _selection(records: dict[str, dict[str, Any]], files: Files) -> list[tuple[str, str, str]]:
    """Alleen beoordeelde, behouden bestanden met exact dezelfde blob en mode als de commit."""
    selected = []
    for path, record in sorted(records.items()):
        item = (record["mode"], record["blob"])
        if (
            record["review"] == "reviewed"
            and record["decision"] == "retain"
            and files.get(path) == item
            and classify(path, record["mode"])[0] != "exclude"
        ):
            selected.append((path, record["mode"], record["blob"]))
    return selected


def _object_id(content: bytes, oid: str) -> str:
    header = b"blob %d\0" % len(content)
    algorithm = hashlib.sha256 if len(oid) == 64 else hashlib.sha1
    return algorithm(header + content).hexdigest()


def _write(target: Path, content: bytes, mode: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(target, flags, 0o755 if mode == "100755" else 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(content)


def export(repo: Path, commit: str, out: Path, *, proef: bool = False) -> dict[str, Any]:
    """Schrijf de selectie naar een nieuwe map; zonder --proef alleen als de releasegate groen is."""
    repo = Path(_git(repo, "rev-parse", "--show-toplevel").decode().strip()).resolve()
    out = out.resolve()
    if out.exists() or out.is_symlink():
        raise ValueError("Doelmap bestaat al.")
    if out == repo or repo in out.parents:
        raise ValueError("Doelmap ligt binnen de repository.")
    files = _tree(repo, commit)
    if MANIFEST in files:
        raise ValueError("Repository bevat zelf al een exportmanifest.")
    license_name, records = catalog = _catalog(repo, files)
    errors = check_catalog(catalog, files, set(), release=True)
    # Symlinks en gitlinks gaan nooit mee; een release met zo'n pad blokkeert expliciet.
    errors += [p for p, (mode, _) in files.items() if mode not in {"100644", "100755"}]
    if errors and not proef:
        raise ExportBlocked(len(errors))
    selected = _selection(records, files)
    tree = _git(repo, "rev-parse", f"{commit}^{{tree}}").decode().strip()
    out.mkdir(parents=True)
    try:
        entries = []
        for path, mode, oid in selected:
            content = _git(repo, "cat-file", "blob", oid)
            if _object_id(content, oid) != oid:
                raise ValueError("Blobinhoud klopt niet met object-ID.")
            _write(out / path, content, mode)
            entries.append(
                {
                    "path": path,
                    "mode": mode,
                    "blob": oid,
                    "sha256": hashlib.sha256(content).hexdigest(),
                    "size": len(content),
                }
            )
        manifest = {
            "schema_version": 1,
            "commit": commit,
            "tree": tree,
            "project_license": license_name,
            "proef": proef,
            "blokkades": len(errors),
            "files": entries,
        }
        raw = json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True) + "\n"
        _write(out / MANIFEST, raw.encode("utf-8"), "100644")
    except BaseException:
        shutil.rmtree(out, ignore_errors=True)
        raise
    return manifest


def verify(out: Path) -> list[str]:
    """Leg de map naast het manifest: ontbrekend, extra, gewijzigd en niet-gewoon is een fout."""
    manifest = json.loads((out / MANIFEST).read_bytes())
    expected = {item["path"]: item for item in manifest["files"]}
    errors = []
    found = set()
    for item in sorted(out.rglob("*")):
        path = item.relative_to(out).as_posix()
        if item.is_symlink():
            errors.append(f"geen-gewoon-bestand: {path}")
        elif item.is_file() and path != MANIFEST:
            found.add(path)
            entry = expected.get(path)
            if entry is None:
                errors.append(f"extra-bestand: {path}")
                continue
            content = item.read_bytes()
            if (len(content), hashlib.sha256(content).hexdigest()) != (
                entry["size"],
                entry["sha256"],
            ):
                errors.append(f"inhoud-gewijzigd: {path}")
            if bool(item.stat().st_mode & 0o100) != (entry["mode"] == "100755"):
                errors.append(f"mode-gewijzigd: {path}")
    errors += [f"ontbreekt: {path}" for path in sorted(set(expected) - found)]
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--commit", metavar="VOLLEDIGE_COMMIT_ID")
    parser.add_argument("--out", type=Path)
    parser.add_argument(
        "--proef", action="store_true", help="intern: schrijf ook met blokkades, alleen beoordeeld"
    )
    parser.add_argument("--controleer", type=Path, metavar="EXPORTMAP")
    args = parser.parse_args(argv)
    if args.controleer is not None:
        try:
            errors = verify(args.controleer)
        except (OSError, ValueError, KeyError, TypeError):
            print("open-source-export: manifest onleesbaar of ontbreekt.", file=sys.stderr)
            return 1
        for error in errors[:20]:
            print(error)
        print(
            f"open-source-export: controle {'mislukt' if errors else 'OK'} ({len(errors)} fouten)."
        )
        return 1 if errors else 0
    if args.commit is None or args.out is None:
        parser.error("--commit en --out zijn verplicht (of gebruik --controleer).")
    try:
        manifest = export(args.repo, args.commit, args.out, proef=args.proef)
    except ExportBlocked as blocked:
        print(f"open-source-export: {blocked.count} blokkades; niets geschreven.", file=sys.stderr)
        return 1
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(f"open-source-export: mislukt ({error}); niets achtergelaten.", file=sys.stderr)
        return 1
    soort = "PROEF met blokkades" if manifest["blokkades"] else "releasegate groen"
    print(
        f"open-source-export: {len(manifest['files'])} bestanden ({soort}); "
        "dit is geen publicatietoestemming."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
