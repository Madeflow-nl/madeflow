"""Inkoopfactuur-extractie: een foto/scan/PDF van een factuur -> gestructureerde regels.

Hergebruikt het HTTP-pad van de pakbon-extractie (zelfde model, zelfde fail-closed
gedrag) met een eigen prompt en output-schema. Een factuur draagt wél prijzen, een
factuurnummer en een totaal; dat totaal is later de controle op de eigen invoer.

Fail-closed: zonder API-key gaat er niets de deur uit, en een onleesbaar document levert
``leesbaar=False`` zonder verzonnen regels.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from recipes.services.recipe_import.ingest import IngestError, to_document_block, to_image_block
from sourcing.services.factuur_prompt import FACTUUR_PROMPT, FACTUUR_SCHEMA
from sourcing.services.pakbon_extract import (
    PakbonExtractClient,
    PakbonExtractError,
    default_client,
)


@dataclass(frozen=True)
class FactuurRegel:
    """Een gelezen factuurregel (nog niet gekoppeld aan een levering).

    ``prijs``/``prijs_soort`` zijn de kern: zonder soort is een bedrag betekenisloos.
    ``leverdatum`` staat alleen gevuld als de factuur hem per regel noemt; hij wordt nooit
    uit de factuurdatum afgeleid.
    """

    ruwe_naam: str
    hoeveelheid: float | None
    eenheid: str
    leverdatum: str | None
    prijs: float | None
    prijs_soort: str
    prijs_incl_btw: bool
    zeker: bool


@dataclass(frozen=True)
class FactuurExtractie:
    """Het resultaat van het lezen van één inkoopfactuur."""

    leverancier: str | None
    factuurdatum: str | None
    factuurnummer: str | None
    totaal: float | None
    totaal_incl_btw: bool
    leesbaar: bool
    regels: list[FactuurRegel]


def build_factuur_content(bestand_path: str | Path) -> list[dict[str, Any]]:
    """Bouw de user-content: het factuurbeeld (of PDF) + een korte instructie."""
    suffix = Path(bestand_path).suffix.lower()
    block = to_document_block(bestand_path) if suffix == ".pdf" else to_image_block(bestand_path)
    return [block, {"type": "text", "text": "Lees deze inkoopfactuur en geef de regels."}]


def extract_factuur(
    bestand_path: str | Path, *, client: PakbonExtractClient | None = None
) -> FactuurExtractie:
    """Lees een inkoopfactuur en geef een gevalideerde ``FactuurExtractie``.

    Fail-closed: een onleesbaar document levert ``leesbaar=False`` + lege regels. API- en
    netwerkfouten propageren als ``PakbonExtractError``, zodat de caller kan retryen.
    """
    client = client or default_client(prompt=FACTUUR_PROMPT, schema=FACTUUR_SCHEMA)
    try:
        content = build_factuur_content(bestand_path)
    except IngestError as exc:
        raise PakbonExtractError(str(exc)) from exc
    return to_extractie(client.extract(content))


def _to_regel(raw: dict[str, Any]) -> FactuurRegel:
    """Map één gelezen regel; ontbrekende velden worden leeg, nooit gegokt."""
    return FactuurRegel(
        ruwe_naam=str(raw.get("ruwe_naam", "")).strip(),
        hoeveelheid=_number(raw.get("hoeveelheid")),
        eenheid=str(raw.get("eenheid", "") or "").strip(),
        leverdatum=raw.get("leverdatum"),
        prijs=_number(raw.get("prijs")),
        prijs_soort=str(raw.get("prijs_soort", "") or "").strip(),
        prijs_incl_btw=bool(raw.get("prijs_incl_btw", False)),
        zeker=bool(raw.get("zeker", True)),
    )


def _number(waarde: Any) -> float | None:
    """Een getal uit de AI-output, of ``None``; een tekst wordt nooit stil 0."""
    if isinstance(waarde, bool) or waarde is None:
        return None
    if isinstance(waarde, int | float):
        return float(waarde)
    return None


def to_extractie(raw: dict[str, Any]) -> FactuurExtractie:
    """Map de (schema-afgedwongen) dict naar het typed resultaat; fail-closed bij onleesbaar."""
    kop = {
        "leverancier": raw.get("leverancier"),
        "factuurdatum": raw.get("factuurdatum"),
        "factuurnummer": raw.get("factuurnummer"),
        "totaal": _number(raw.get("totaal")),
        "totaal_incl_btw": bool(raw.get("totaal_incl_btw", True)),
    }
    if not bool(raw.get("leesbaar", False)):
        return FactuurExtractie(leesbaar=False, regels=[], **kop)  # type: ignore[arg-type]
    regels = [
        _to_regel(regel)
        for regel in raw.get("regels", [])
        if isinstance(regel, dict) and str(regel.get("ruwe_naam", "")).strip()
    ]
    return FactuurExtractie(leesbaar=True, regels=regels, **kop)  # type: ignore[arg-type]
