"""Controleer actieve gettextcopy zonder de werkboom of taalvrijgave te wijzigen."""

from __future__ import annotations

import argparse
import fnmatch
import json
import re
import shutil
from collections import Counter
from pathlib import Path
from string import Formatter
from tempfile import TemporaryDirectory
from typing import Any

from django.conf import settings

from core.language_policy import SUPPORTED_LANGUAGES
from scripts.i18n_catalog import CatalogError, Message, MessageKey, read_catalog
from scripts.i18n_extract import DOMAINS, IGNORE, extract_catalogs

Identity = tuple[str, MessageKey]
Manifest = dict[Identity, dict[str, list[str]]]
# Runtime-data (niet onder docs/): release_languages draait deze check ook in de Docker-image.
MANIFEST = "i18n/batches.json"
PERCENT = re.compile(r"%%|%\(([^)]+)\)[#0 +\-]*\d*(?:\.\d+)?([diouxXeEfFgGcrsa])")


def _identity(item: dict[str, Any]) -> Identity:
    domain, context, msgid, plural = (
        item["domain"],
        item.get("context"),
        item["msgid"],
        item.get("plural"),
    )
    if (
        domain not in DOMAINS
        or not isinstance(msgid, str)
        or not msgid
        or (context is not None and not isinstance(context, str))
        or (plural is not None and (not isinstance(plural, str) or not plural))
    ):
        raise CatalogError("Ongeldige tekstidentiteit in manifest")
    return domain, (context, msgid, plural)


def _manifest(root: Path) -> Manifest:
    data = json.loads((root / MANIFEST).read_text())
    records: Manifest = {}
    batch_ids = set()
    try:
        if data["schema_version"] != 1 or data["languages"] != list(SUPPORTED_LANGUAGES):
            raise CatalogError("Onbekend manifestcontract")
        for batch in data["batches"]:
            if batch["id"] in batch_ids or batch["status"] not in (
                "planned",
                "implemented",
                "verified",
            ):
                raise CatalogError("Dubbele batch of onbekende status")
            batch_ids.add(batch["id"])
            if batch["status"] == "planned":
                continue
            if not 0 < len(batch["messages"]) <= 12:
                raise CatalogError("Actieve batch vereist 1 tot 12 teksten")
            for item in batch["messages"]:
                identity = _identity(item)
                translations = item["translations"]
                if identity in records or set(translations) != set(SUPPORTED_LANGUAGES):
                    raise CatalogError("Dubbele teksteigenaar of ontbrekende manifesttaal")
                source = [identity[1][1]] + ([identity[1][2]] if identity[1][2] else [])
                if translations["nl"] != source:
                    raise CatalogError("NL moet expliciet de bronvormen bevatten")
                for forms in translations.values():
                    if (
                        not isinstance(forms, list)
                        or len(forms) != len(source)
                        or not all(isinstance(value, str) and value.strip() for value in forms)
                    ):
                        raise CatalogError("Ontbrekende manifestvorm")
                records[identity] = translations
    except (KeyError, TypeError, ValueError) as error:
        raise CatalogError(f"Ongeldig batchmanifest: {error}") from error
    return records


def _placeholders(value: str) -> Counter[tuple[str, str, str]]:
    result: Counter[tuple[str, str, str]] = Counter()
    for match in PERCENT.finditer(value):
        if match[1] is not None:
            result[("percent", match[1], match[2])] += 1
    if "%(" in PERCENT.sub("", value):
        raise CatalogError("Kapotte benoemde placeholder")
    try:
        for _, name, spec, conversion in Formatter().parse(value):
            if name is not None:
                if not name.isidentifier():
                    raise CatalogError("Gebruik benoemde placeholders")
                result[("brace", name, f"{spec}:{conversion}")] += 1
    except ValueError as error:
        raise CatalogError(f"Kapotte placeholder: {error}") from error
    return result


def _check_message(domain: str, language: str, message: Message, expected: list[str]) -> None:
    source = [message.key[1]] + ([message.key[2]] if message.key[2] else [])
    if message.fuzzy or set(message.forms) != set(range(len(source))):
        raise CatalogError(f"Onzekere of ontbrekende vorm: {language} {message.key}")
    for index, original in enumerate(source):
        value = message.forms[index]
        signature = _placeholders(original)
        if not value.strip() or _placeholders(value) != signature:
            raise CatalogError(f"Lege tekst of foutieve placeholder: {language} {message.key}")
        if domain == "djangojs" and any(
            kind == "percent" and conversion != "s" for kind, _, conversion in signature
        ):
            raise CatalogError("Django JS-interpolatie vereist benoemde %s-vormen")
        if value != expected[index]:
            raise CatalogError(f"Vertaling wijkt af van manifest: {language} {message.key}")


def _ignored(folder: str, names: list[str]) -> set[str]:
    ignored = set()
    for name in names:
        path = Path(folder) / name
        if (
            name.startswith(".")
            or path.is_symlink()
            or any(fnmatch.fnmatch(name, pattern) for pattern in IGNORE)
            or (path.is_file() and path.suffix not in (".py", ".html", ".txt", ".js"))
        ):
            ignored.add(name)
    return ignored


def _source_keys(root: Path) -> set[Identity]:
    with TemporaryDirectory() as temporary:
        mirror = Path(temporary) / "source"
        shutil.copytree(root, mirror, ignore=_ignored)
        # Alleen headers overnemen: zo verdwijnen ook alle IDs wanneer de laatste broncall weg is.
        for language in SUPPORTED_LANGUAGES:
            plural = "n > 1" if language == "fr" else "n != 1"
            header = (
                'msgid ""\nmsgstr ""\n'
                f'"Language: {language}\\n"\n'
                '"Content-Type: text/plain; charset=UTF-8\\n"\n'
                f'"Plural-Forms: nplurals=2; plural=({plural});\\n"\n'
            )
            for domain in DOMAINS:
                path = mirror / "locale" / language / "LC_MESSAGES" / f"{domain}.po"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(header, encoding="utf-8")
        extract_catalogs(mirror)
        return {
            (domain, key)
            for domain in DOMAINS
            for key in read_catalog(mirror / "locale/nl/LC_MESSAGES" / f"{domain}.po").messages
        }


def check_catalogs(root: Path) -> int:
    records = _manifest(root)
    if set(records) != _source_keys(root):
        raise CatalogError("Actieve bronteksten en manifest wijken af")
    for domain in DOMAINS:
        identities = {key for item_domain, key in records if item_domain == domain}
        for language in SUPPORTED_LANGUAGES:
            catalog = read_catalog(root / "locale" / language / "LC_MESSAGES" / f"{domain}.po")
            indices = (0, 0, 1) if language == "fr" else (1, 0, 1)
            if (
                catalog.language != language
                or catalog.num_plurals != 2
                or catalog.plural_indices != indices
            ):
                raise CatalogError(f"Onjuiste taal-/pluralheader: {language}/{domain}")
            if set(catalog.messages) != identities:
                raise CatalogError(f"Catalogusidentiteiten wijken af: {language}/{domain}")
            for key, message in catalog.messages.items():
                _check_message(domain, language, message, records[(domain, key)][language])
    return len(records)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    settings.configure(USE_I18N=True)
    try:
        count = check_catalogs(args.root)
    except (CatalogError, OSError) as error:
        parser.exit(1, f"FAIL: {error}\n")
    print(f"PASS: {count} actieve teksten in bron, manifest en vier talen; geen taalvrijgave")


if __name__ == "__main__":
    main()
