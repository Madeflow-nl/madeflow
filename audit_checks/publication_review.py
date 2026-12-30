"""Pure, fail-closed voorwaarden voor private ontwikkeling en publieke selectie."""

from __future__ import annotations

import json
import re
from pathlib import PurePosixPath
from typing import Any

from audit_checks.open_source_inventory import _under, _unsafe, classify

Catalog = tuple[str, dict[str, dict[str, Any]]]
Files = dict[str, tuple[str, str]]
PROOFS = {"privacy", "rights", "configuration"}
FIELDS = {"path", "blob", "mode", "review", "decision", "reason", "checks"}


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Dubbele JSON-key in register.")
        result[key] = value
    return result


def _shape(value: Any, keys: set[str]) -> bool:
    return isinstance(value, dict) and set(value) == keys


def _validate_record(record: Any) -> None:
    if not _shape(record, FIELDS):
        raise ValueError("Ongeldige registervelden.")
    if not all(isinstance(record[key], str) for key in FIELDS - {"checks"}):
        raise ValueError("Registervelden moeten tekst zijn.")
    if _unsafe(record["path"]) or not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", record["blob"]):
        raise ValueError("Ongeldig registerpad of blob-ID.")
    if record["mode"] not in {"100644", "100755"}:
        raise ValueError("Alleen gewone bestanden in het register.")
    if record["review"] not in {"reviewed", "pending"}:
        raise ValueError("Onbekende reviewstatus.")
    if record["decision"] not in {"retain", "adapt", "exclude"} or not record["reason"].strip():
        raise ValueError("Onbekend besluit of ontbrekende reden.")
    if not _shape(record["checks"], PROOFS) or not all(
        isinstance(value, str) for value in record["checks"].values()
    ):
        raise ValueError("Ongeldige bewijsvelden.")


def parse_catalog(raw: bytes) -> Catalog:
    """Lees gesloten schema; geen bestandsinhoud of gevonden waarde in foutmeldingen."""
    data = json.loads(raw, object_pairs_hook=_unique_object)
    if not _shape(data, {"schema_version", "project_license", "entries"}):
        raise ValueError("Ongeldig registerschema.")
    if type(data["schema_version"]) is not int or data["schema_version"] != 1:
        raise ValueError("Onbekende schemaversie.")
    if not isinstance(data["project_license"], str) or not isinstance(data["entries"], list):
        raise ValueError("Ongeldige licentie of entrylijst.")
    records = {}
    for record in data["entries"]:
        _validate_record(record)
        if record["path"] in records:
            raise ValueError("Dubbel registerpad.")
        records[record["path"]] = record
    return data["project_license"], records


def _dangerous(path: str) -> bool:
    raw_name = PurePosixPath(path).name
    name = raw_name.casefold()
    env = (
        name == ".env" or name.startswith(".env.") or name.endswith(".env")
    ) and raw_name != ".env.example"
    return (
        _unsafe(path)
        or env
        or name in {"id_rsa", "id_ed25519", "id_ecdsa", "id_dsa"}
        or name.endswith((".sqlite", ".sqlite3", ".db", ".dump", ".pem", ".key", ".p12", ".pfx"))
        or _under(
            path,
            (
                "backups",
                "tests-browser/.auth",
                "tests-browser/.visual-auth",
                "docs/juridisch/uitgaand",
            ),
        )
    )


def _message(code: str, path: str) -> str:
    return f"{code}: {json.dumps(path, ensure_ascii=True)}"


def _check_added(files: Files, added: set[str], records: dict[str, dict[str, Any]]) -> list[str]:
    errors = []
    for path in sorted(added):
        if path not in files:
            raise ValueError("Nieuw pad ontbreekt uit de doel-tree.")
        mode, _ = files[path]
        if _dangerous(path) or mode not in {"100644", "100755"}:
            errors.append(_message("nieuw-risicoartefact", path))
        elif classify(path, mode)[0] != "exclude" and path not in records:
            errors.append(_message("nieuw-bestand-registreren-als-pending", path))
    return errors


def _release_checks(
    license_name: str, records: dict[str, dict[str, Any]], files: Files
) -> list[str]:
    errors = []
    selected = set()
    if not license_name.strip():
        errors.append("projectlicentie-ontbreekt")
    for path, (mode, _) in sorted(files.items()):
        if classify(path, mode)[0] == "exclude":
            continue
        record = records.get(path)
        if record is None or record["review"] != "reviewed" or record["decision"] == "adapt":
            errors.append(_message("release-beoordeling-ontbreekt", path))
        elif record["decision"] == "retain":
            selected.add(path)
            if not all(value.strip() for value in record["checks"].values()):
                errors.append(_message("release-bewijs-ontbreekt", path))
    if not selected.intersection({"LICENSE", "LICENSE.md", "LICENSE.txt", "COPYING"}):
        errors.append("geselecteerde-projectlicentietekst-ontbreekt")
    return errors


def check_catalog(
    catalog: Catalog,
    files: Files,
    added: set[str],
    *,
    release: bool = False,
    previous: Catalog | None = None,
) -> list[str]:
    """Controleer exacte beoordelingen; legacy blijft privé mogelijk maar nooit impliciet publiek."""
    license_name, records = catalog
    errors = []
    if previous is not None:
        for path, record in previous[1].items():
            if record["review"] == "reviewed" and path not in records:
                errors.append(_message("beoordeling-verdwenen-gebruik-expliciet-pending", path))
    for path, record in sorted(records.items()):
        if record["review"] == "reviewed" and files.get(path) != (record["mode"], record["blob"]):
            errors.append(_message("beoordeling-verouderd-herbeoordeel-of-pending", path))
        if classify(path, record["mode"])[0] == "exclude" and record["decision"] != "exclude":
            errors.append(_message("intern-pad-niet-selecteerbaar", path))
    errors.extend(_check_added(files, added, records))
    if release:
        errors.extend(_release_checks(license_name, records, files))
    return errors
