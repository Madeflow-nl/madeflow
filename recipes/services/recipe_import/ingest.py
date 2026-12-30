"""Ingest-service: een geupload bronbestand omzetten naar genormaliseerde invoer.

Eerste stap van de recepten-import-pijplijn (bestand -> ingest -> parse -> ...).
Excel wordt platgeslagen naar leesbare tekst (alle tabs, samengevoegde cellen en
formule-UITKOMSTEN); foto en PDF worden Claude content-blocks (base64). Hier
gebeurt geen Claude-call (dat is de parse-stap) en geen DB-schrijf. Tenant-
agnostisch: de functies krijgen een pad of een ``RecipeImport``, nooit
``request.tenant``.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from core.xlsx_limits import XlsxError
from core.xlsx_process import extract_xlsx
from recipes.models_import import RecipeImportKind

if TYPE_CHECKING:
    from recipes.models_import import RecipeImport


class IngestError(Exception):
    """Bronbestand kon niet genormaliseerd worden (corrupt, leeg of verkeerd type)."""


# Claude-ondersteunde beeldtypes -> media_type. Onbekend = fail-closed.
_IMAGE_MEDIA_TYPES: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".gif": "image/gif",
    ".webp": "image/webp",
}


@dataclass(frozen=True)
class NormalizedInput:
    """Genormaliseerde invoer voor de parse-stap.

    ``payload`` = platte tekst (Excel) of een Claude content-block dict (foto/PDF).
    """

    kind: str
    payload: str | dict[str, object]


def ingest(recipe_import: RecipeImport) -> NormalizedInput:
    """Dispatch op ``kind`` en lever de genormaliseerde invoer voor de parse-stap."""
    path = recipe_import.source_file.path
    kind = recipe_import.kind
    if kind == RecipeImportKind.EXCEL:
        return NormalizedInput(kind=kind, payload=flatten_excel(path))
    if kind == RecipeImportKind.FOTO:
        return NormalizedInput(kind=kind, payload=to_image_block(path))
    if kind == RecipeImportKind.PDF:
        return NormalizedInput(kind=kind, payload=to_document_block(path))
    raise IngestError(f"Onbekend bronbestand-type: {kind!r}")


def flatten_excel(path: str | Path) -> str:
    """Sla een ``.xlsx`` plat naar leesbare tekst.

    Leest twee keer: 1x met ``data_only=True`` (gecachte formule-uitkomsten) en
    1x met de formules zelf. De grammen in een bakkers-Excel zijn dagspecifiek,
    dus de uitgerekende getallen horen mee zodat de parse-stap ze kan zien.
    """
    try:
        with Path(path).open("rb") as source:
            return extract_xlsx(source)
    except (XlsxError, OSError) as exc:
        raise IngestError(
            "Kon Excel niet veilig lezen. Gebruik een geldig, kleiner .xlsx-bestand."
        ) from exc


def to_image_block(path: str | Path) -> dict[str, object]:
    """Bouw een Claude image content-block (base64) uit een beeldbestand."""
    media_type = _IMAGE_MEDIA_TYPES.get(Path(path).suffix.lower())
    if media_type is None:
        raise IngestError(f"Niet-ondersteund beeldtype: {Path(path).suffix!r}")
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": _read_base64(path),
        },
    }


def to_image_block_from_bytes(raw: bytes, media_type: str) -> dict[str, object]:
    """Bouw een image content-block uit bytes die al in het geheugen staan.

    Voor bellers die het beeld eerst bewerken (de pakbonlezing zet de foto rechtop en
    schaalt hem naar de modellimiet) en dus niet het bestand op schijf willen versturen.
    """
    if not raw:
        raise IngestError("Leeg beeld.")
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.standard_b64encode(raw).decode("ascii"),
        },
    }


def to_document_block(path: str | Path) -> dict[str, object]:
    """Bouw een Claude document content-block (base64) uit een PDF-bestand."""
    return {
        "type": "document",
        "source": {
            "type": "base64",
            "media_type": "application/pdf",
            "data": _read_base64(path),
        },
    }


def _read_base64(path: str | Path) -> str:
    """Lees een bestand en geef de base64-ascii-string; lege/onleesbare = IngestError."""
    try:
        raw = Path(path).read_bytes()
    except OSError as exc:
        raise IngestError(f"Kon bestand niet lezen: {type(exc).__name__}") from exc
    if not raw:
        raise IngestError("Leeg bestand.")
    return base64.standard_b64encode(raw).decode("ascii")
