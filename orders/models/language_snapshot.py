"""Contract voor de getoonde teksten op een orderregel (COMMIT_47, docs/features/meertaligheid.md).

Een orderregel bewaart welke product-, variant- en optietekst de klant werkelijk zag, in
welke taal en tegen welke bron- en vertaalversie. De ordertaal (`Order.language`) is de taal
van de schermen; de teksttaal per regel kan daarvan verschillen (FR-scherm, NL-brontekst).
Oude regels zonder bewijs heten `legacy_nl`; die worden nooit uit actuele content
aangevuld. Pas een schrijver die het bewijs vastlegt zet `recorded`. Een vrije regel heeft
geen productbron: `literal` zegt dat de omschrijving letterlijk is ingevoerd en nooit vertaald
wordt (COMMIT_54); de tekst zelf staat in `line_description`.
"""

from __future__ import annotations

import re
from typing import Any

from core.language_policy import SUPPORTED_LANGUAGES

SNAPSHOT_LEGACY_NL = "legacy_nl"
SNAPSHOT_RECORDED = "recorded"
SNAPSHOT_LITERAL = "literal"
SNAPSHOT_STATUS_CHOICES = [
    (SNAPSHOT_LEGACY_NL, "Oud, zonder bewijs (Nederlands)"),
    (SNAPSHOT_RECORDED, "Vastgelegd bij het bestellen"),
    (SNAPSHOT_LITERAL, "Letterlijk ingevoerd, nooit vertaald"),
]
# Herkomst van een letterlijke regel; geen fictieve productbron of taal.
LITERAL_FREE_LINE = {"origin": "free_line"}
LANGUAGE_CHOICES = [(code, code) for code in SUPPORTED_LANGUAGES]

_HASH = re.compile(r"[0-9a-f]{64}")
_ENTRY_KEYS = {"text", "language", "source_hash", "version"}


class TextSnapshotError(ValueError):
    """Snapshot past niet in het contract; `code` is stabiel voor tests."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _check_entry(entry: Any) -> None:
    if not isinstance(entry, dict) or set(entry) != _ENTRY_KEYS:
        raise TextSnapshotError("entry_shape")
    if not isinstance(entry["text"], str) or not entry["text"].strip():
        raise TextSnapshotError("empty_text")
    if entry["language"] not in SUPPORTED_LANGUAGES:
        raise TextSnapshotError("unsupported_language")
    if entry["language"] == "nl":
        # NL is de bron zelf: geen vertaalversie.
        if entry["version"] is not None:
            raise TextSnapshotError("version_on_source")
        return
    version = entry["version"]
    if type(version) is not int or version < 1:
        raise TextSnapshotError("invalid_version")
    if not isinstance(entry["source_hash"], str) or not _HASH.fullmatch(entry["source_hash"]):
        raise TextSnapshotError("invalid_source_hash")


def validate_text_snapshot(data: Any) -> None:
    """Fail-closed: `product` verplicht, `variant` optioneel, `options` een lijst; niets anders."""
    if not isinstance(data, dict) or "product" not in data:
        raise TextSnapshotError("missing_product")
    if set(data) - {"product", "variant", "options"}:
        raise TextSnapshotError("unknown_key")
    _check_entry(data["product"])
    if "variant" in data:
        _check_entry(data["variant"])
    options = data.get("options", [])
    if not isinstance(options, list):
        raise TextSnapshotError("options_shape")
    for entry in options:
        _check_entry(entry)


def validate_literal_snapshot(data: Any, has_product: bool) -> None:
    """Fail-closed: een letterlijke regel heeft geen product en alleen herkomst `free_line`."""
    if has_product:
        raise TextSnapshotError("literal_with_product")
    if data != LITERAL_FREE_LINE:
        raise TextSnapshotError("literal_shape")
