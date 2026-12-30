"""Vertaalde eigen inhoud in bulk uitlezen met NL-terugval (docs/features/meertaligheid.md).

Per modelsoort hoogstens één query, binnen de tenant. Een vertaling telt alleen als haar
bronhash nog bij de actuele NL-tekst hoort; anders, of zonder vertaling, komt de actuele
NL-tekst terug met `fallback=True`. Het resultaat noemt de echte taal en versie, zodat UI
en snapshots weten wat er werkelijk getoond is. Leest alleen.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from typing import Any

from core.models import Tenant
from core.translation_content import CONTENT_FIELDS, source_hash
from core.translation_models import TranslatedText


@dataclass(frozen=True)
class ResolvedText:
    """De tekst die getoond wordt, met de taal en versie waarin hij werkelijk is."""

    text: str
    language: str
    translation_version: int | None
    fallback: bool


def resolve_translations(
    *,
    tenant: Tenant,
    language: str,
    kind: str,
    sources: Sequence[Any],
    translation_model: type[TranslatedText],
    relation: str,
) -> dict[tuple[int, str], ResolvedText]:
    """Geef per (bron-id, veld) de tekst in `language` of de actuele NL-terugval.

    Waarheids-contract: hoogstens één query (geen bij NL of een lege lijst), alleen
    vertalingen van deze tenant, alleen allowlist-velden, en een verouderde vertaling
    wordt nooit getoond. Bronvelden buiten de allowlist (prijs, allergenen) raakt dit niet.
    """
    # audit: geen gebruikersactie - leest alleen.
    fields = CONTENT_FIELDS[kind]
    rows: dict[tuple[int, str], Any] = {}
    if language != "nl" and sources:
        query = translation_model.objects.for_tenant(tenant).filter(  # type: ignore[attr-defined]
            language=language, **{f"{relation}_id__in": [source.pk for source in sources]}
        )
        rows = {(getattr(row, f"{relation}_id"), row.field): row for row in query}
    resolved: dict[tuple[int, str], ResolvedText] = {}
    for source in sources:
        for name, spec in fields.items():
            current = str(getattr(source, spec.field) or "")
            row = rows.get((source.pk, name))
            if row is not None and row.source_hash == source_hash(kind, name, current):
                resolved[(source.pk, name)] = ResolvedText(
                    row.text, row.language, row.translation_version, False
                )
            else:
                missing = language != "nl" and bool(current.strip())
                resolved[(source.pk, name)] = ResolvedText(current, "nl", None, missing)
    return resolved


def toon_op_instantie(
    texts: dict[tuple[int, str], ResolvedText],
    kind: str,
    source: Any,
    overslaan: Collection[str] = (),
) -> None:
    """Zet geldige vertalingen in het geheugen op `source`, alleen voor weergave.

    `nl_terugval` noemt de velden die Nederlands blijven terwijl een andere taal gevraagd
    is. Een instantie met vertaalde tekst krijgt `_vertaalde_weergave` en weigert `save()`
    (`core.translation_models.weiger_vertaalde_weergave`).
    """
    terugval = set()
    for veld in CONTENT_FIELDS[kind]:
        resolved = texts.get((source.pk, veld))
        if resolved is None or veld in overslaan:
            continue
        if resolved.fallback:
            terugval.add(veld)
        elif resolved.language != "nl":
            setattr(source, veld, resolved.text)
            source._vertaalde_weergave = True
    source.nl_terugval = frozenset(terugval)
