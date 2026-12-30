"""Lees gevalideerde gettext-invoer met behoud van context, lege vormen en fuzzy."""

from __future__ import annotations

import ast
import gettext
import re
import shutil
import struct
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

MessageKey = tuple[str | None, str, str | None]


class CatalogError(ValueError):
    """De catalogus kan niet betrouwbaar worden gecontroleerd."""


@dataclass(frozen=True)
class Message:
    key: MessageKey
    forms: dict[int, str]
    fuzzy: bool


@dataclass(frozen=True)
class Catalog:
    language: str
    num_plurals: int
    plural_indices: tuple[int, ...]
    messages: dict[MessageKey, Message]


def _tool(program: str, *args: str) -> bytes:
    executable = shutil.which(program)
    if executable is None:
        raise CatalogError(f"GNU gettext ontbreekt: {program}")
    result = subprocess.run(  # noqa: S603 - vaste gettext-programma's met lokale catalogusinput.
        [executable, *args],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise CatalogError(result.stderr.decode("utf-8", errors="replace"))
    return result.stdout


def _message(fields: dict[str, str], fuzzy: bool) -> Message:
    key = (fields.get("msgctxt"), fields["msgid"], fields.get("msgid_plural"))
    if key[2] is None:
        forms = {0: fields["msgstr"]}
    else:
        forms = {
            int(name[7:-1]): value for name, value in fields.items() if name.startswith("msgstr[")
        }
    return Message(key, forms, fuzzy)


def _parse(source: str) -> dict[MessageKey, Message]:
    messages: dict[MessageKey, Message] = {}
    fields: dict[str, str] = {}
    current = ""
    fuzzy = False
    # Eén lineaire doorgang door genormaliseerde PO, inclusief vervolgregels.
    for line in [*source.splitlines(), ""]:
        if not line:
            if fields and (fields.get("msgid") or "msgctxt" in fields):
                message = _message(fields, fuzzy)
                if message.key in messages:
                    raise CatalogError(f"Dubbele tekstidentiteit: {message.key}")
                messages[message.key] = message
            fields, current, fuzzy = {}, "", False
        elif line.startswith("#,"):
            fuzzy = fuzzy or "fuzzy" in {flag.strip() for flag in line[2:].split(",")}
        elif line.startswith("#"):
            continue
        elif line.startswith('"') and current:
            fields[current] += ast.literal_eval(line)
        else:
            match = re.fullmatch(r'(msgctxt|msgid_plural|msgid|msgstr(?:\[\d+\])?) (".*")', line)
            if not match or match[1] in fields:
                raise CatalogError(f"Onverwachte PO-constructie: {line}")
            current = match[1]
            fields[current] = ast.literal_eval(match[2])
    return messages


def read_catalog(path: Path) -> Catalog:
    """Valideer en normaliseer met GNU; schrijf geen MO of gewijzigde PO op schijf."""
    name = str(path.resolve())
    compiled = _tool("msgfmt", "--check", "--check-format", "-o", "-", name)
    normalized = _tool("msgattrib", "--no-obsolete", "--no-wrap", "--no-escape", name)
    try:
        catalog = gettext.GNUTranslations(BytesIO(compiled))
        # GNUTranslations._parse zet deze functie dynamisch; typeshed declareert haar niet.
        plural: Callable[[int], int] = catalog.plural  # type: ignore[attr-defined]
        count = re.search(r"\bnplurals\s*=\s*(\d+)\s*;", catalog.info().get("plural-forms", ""))
        return Catalog(
            language=catalog.info().get("language", ""),
            num_plurals=int(count[1]) if count else 0,
            plural_indices=tuple(plural(count) for count in (0, 1, 2)),
            messages=_parse(normalized.decode("utf-8")),
        )
    except (OSError, ValueError, LookupError, EOFError, SyntaxError, struct.error) as error:
        raise CatalogError(f"Ongeldige catalogus {path}: {error}") from error
