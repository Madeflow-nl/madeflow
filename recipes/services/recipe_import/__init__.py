"""Recepten-import services (de tenant-agnostische motor).

De pijplijn: bestand -> ingest -> parse (Claude) -> match/classificeer -> confirm.
Hier woont COMMIT_4 (ingest); de overige stappen landen in latere commits.
"""

from __future__ import annotations

from recipes.services.recipe_import.ingest import (
    IngestError,
    NormalizedInput,
    flatten_excel,
    ingest,
    to_document_block,
    to_image_block,
)

__all__ = [
    "IngestError",
    "NormalizedInput",
    "flatten_excel",
    "ingest",
    "to_document_block",
    "to_image_block",
]
