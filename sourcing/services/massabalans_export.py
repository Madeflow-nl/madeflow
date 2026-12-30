"""Export van de massabalans naar CSV (sourcing C8d).

De Skal-inspecteur wil het overzicht ter plaatse kunnen inzien/meenemen. De export
draait op dezelfde ``compute_massabalans``-regels als het scherm; hier worden ze naar
nette kolommen vertaald (grammen -> kg met NL-komma, status -> Nederlandse naam). De
``export_rijen``-helper is gedeeld met de PDF-bouwer (``sourcing/pdf/massabalans_pdf``)
zodat CSV en PDF gegarandeerd dezelfde cijfers tonen.

Read-only: geen opslag, geen mutatie. De ``gegenereerd``-tijdstempel komt van de caller
(de view) zodat deze module deterministisch/klok-vrij blijft.
"""

from __future__ import annotations

import io
from decimal import Decimal

from core.csv_veilig import veilige_writer
from sourcing.services.massabalans import DRIFT_STATUS_LABEL, MassabalansRegel
from sourcing.services.versiefouten import versiefout_tekst

UTF8_BOM = b"\xef\xbb\xbf"  # zodat Excel de UTF-8 + NL-komma's goed leest

KOLOMMEN = [
    "Ingredient",
    "Beginvoorraad (kg)",
    "Begin geteld op",
    "Ingekocht (kg)",
    "Verbruikt (kg)",
    "Verwacht (kg)",
    "Geteld (kg)",
    "Drift (kg)",
    "Status",
]


def _kg(grams: Decimal) -> str:
    """Grammen -> kg-getal met NL-komma, 1 decimaal (geen eenheid; die staat in de kop)."""
    return f"{(grams / Decimal(1000)).quantize(Decimal('0.1'))}".replace(".", ",")


def _kg_signed(grams: Decimal) -> str:
    """Drift in kg met expliciet teken (+/-), 0 zonder teken."""
    kg = (grams / Decimal(1000)).quantize(Decimal("0.1"))
    if kg == 0:
        kg = kg.copy_abs()  # geen '-0,0'
    teken = "+" if kg > 0 else ""
    return f"{teken}{kg}".replace(".", ",")


def _leeg(regel: MassabalansRegel) -> str:
    """Geen getal: niet meetbaar (eenheid) of onbekend (nog nooit geteld vóór de periode)."""
    return "onbekend" if regel.meetbaar else "niet meetbaar"


def export_rijen(regels: list[MassabalansRegel]) -> list[list[str]]:
    """De data-rijen (zonder kop) als tekstcellen - gedeeld door CSV en PDF.

    Niet-meetbaar/geen-telling leveren een woord i.p.v. een verzonnen getal (fail-closed,
    spiegelt het scherm). Beginvoorraad = de laatste telling vóór de periode plus de stroom
    sindsdien, met de teldatum ernaast (van telling naar telling, 23 nov 2026).
    """
    rijen: list[list[str]] = []
    for r in regels:
        rijen.append(
            [
                r.naam,
                _kg(r.begin_g) if r.begin_g is not None else _leeg(r),
                r.begin_bron.strftime("%d-%m-%Y") if r.begin_bron and r.meetbaar else "-",
                _kg(r.ingekocht_g),
                _kg(r.verbruikt_g),
                _kg(r.verwacht_g) if r.verwacht_g is not None else _leeg(r),
                _kg(r.geteld_g) if r.geteld_g is not None else "niet geteld",
                _kg_signed(r.drift_g) if r.drift_g is not None else "-",
                DRIFT_STATUS_LABEL[r.drift_status],
            ]
        )
    return rijen


def build_massabalans_csv(
    regels: list[MassabalansRegel],
    *,
    bakkerij: str,
    periode_label: str,
    gegenereerd: str,
    versiefouten: list[str] | None = None,
) -> bytes:
    """Bouw de massabalans-CSV (puntkomma-gescheiden, UTF-8 met BOM) als bytes.

    Kop-regels (bakkerij + periode + gegenereerd-op) zodat het los bestand zelf-verklarend
    is voor de Skal-inspecteur; daarna de kolomkoppen + één regel per bio-ingredient.
    """
    out = io.StringIO()
    writer = veilige_writer(out, delimiter=";", lineterminator="\n")
    writer.writerow(["Massabalans (SKAL / biologisch)"])
    writer.writerow([f"Bakkerij: {bakkerij}"])
    writer.writerow([f"Periode: {periode_label}"])
    writer.writerow([f"Gegenereerd: {gegenereerd}"])
    if versiefouten:
        writer.writerow([versiefout_tekst(versiefouten)])
    writer.writerow([])
    writer.writerow(KOLOMMEN)
    for rij in export_rijen(regels):
        writer.writerow(rij)
    return UTF8_BOM + out.getvalue().encode("utf-8")
