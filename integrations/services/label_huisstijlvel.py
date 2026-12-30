"""Huisstijllabel: het label van de vervoerder midden op een A5-vel (PLAN_HUISSTIJLLABEL).

Volgorde per label (per collo één vel):
1. het A6-label van MyParcel gecentreerd op een staand A5-vel;
2. het eigen blok uit ``label_opmaak`` (logo, naam, "Voor", afzender);
3. de geüploade versiering (PNG, staand A5) over het hele vel, maar alleen binnen de vrije
   vlakken: de rand van het vel rond het label en het vlak van het eigen blok. Het PostNL-deel
   (adresvak, barcode, Franco, collo) ligt buiten de clip en wordt nooit beschilderd.

Labels die al bij het ophalen zijn opgemaakt (``Zending.opgemaakt``) en labels met een onbekende
layout komen kaal op A5: geen tweede blok, geen versiering. Elke fout geeft het kale label op A5;
lukt ook dat niet, dan het label zoals het was. Een label mag nooit sneuvelen op de opmaak.
"""

from __future__ import annotations

from io import BytesIO
from typing import Any

from pypdf import PageObject, PdfReader, PdfWriter, Transformation
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import FILL_EVEN_ODD, Canvas

from core.logging import get_logger
from integrations.services.label_opmaak import (
    LIGGEND_H,
    MM,
    Huisstijl,
    _heenblok,
    _layout_bekend,
)

logger = get_logger(__name__)

A5_B, A5_H = 419.53, 595.28  # staand, pt
A6_B, A6_H = LIGGEND_H, 420.94  # het label van MyParcel: staand A6, inhoud een kwartslag gedraaid
OX, OY = (A5_B - A6_B) / 2, (A5_H - A6_H) / 2

# Vlakken van het eigen blok waar de versiering wél mag komen (liggend, mm vanaf linksboven).
# Afgeleid van ``WIT`` maar zonder overlap: de clip werkt even-oneven, een overlap zou een gat geven.
VRIJ_IN_LABEL = ((0.0, 0.0, 118.0, 24.0), (0.0, 24.0, 71.0, 71.5))

Rechthoek = tuple[float, float, float, float]  # x, y, breedte, hoogte in pt op het A5-vel


def label_rechthoek() -> Rechthoek:
    """Waar het A6-label op het A5-vel staat."""
    return (OX, OY, A6_B, A6_H)


def naar_vel(x0: float, y0: float, x1: float, y1: float) -> Rechthoek:
    """Liggende mm-rechthoek van het label naar pt op het staande A5-vel.

    Dezelfde draaiing als ``_heenblok``: liggend (x, y) -> staand (y, hoogte - x), met y vanaf
    de onderkant van de liggende leesrichting.
    """
    links = OX + LIGGEND_H - y1 * MM
    onder = OY + A6_H - x1 * MM
    return (links, onder, (y1 - y0) * MM, (x1 - x0) * MM)


def vrije_vlakken() -> list[Rechthoek]:
    """De vlakken binnen het label waar de versiering mag komen (het eigen blok)."""
    return [naar_vel(*vlak) for vlak in VRIJ_IN_LABEL]


def huisstijlvel(
    label_pdf: bytes,
    *,
    stijl: Huisstijl,
    ontvanger: str,
    ordernummer: str,
    versiering: bytes | None,
    opgemaakt: bool,
) -> bytes:
    """Elk label (collo) op een eigen A5-vel; fail-safe naar kaal op A5."""
    try:
        reader = PdfReader(BytesIO(label_pdf))
        bekend = bool(reader.pages) and all(_layout_bekend(p) for p in reader.pages)
        opmaken = bekend and not opgemaakt
        writer = PdfWriter()
        for pagina in reader.pages:
            vel = _leeg_vel()
            vel.merge_transformed_page(pagina, Transformation().translate(OX, OY))
            if opmaken:
                blok = PdfReader(
                    BytesIO(_heenblok(stijl, ontvanger, ordernummer, A6_B, A6_H))
                ).pages[0]
                vel.merge_transformed_page(blok, Transformation().translate(OX, OY))
                if versiering:
                    vel.merge_page(PdfReader(BytesIO(_versieringslaag(versiering))).pages[0])
            writer.add_page(vel)
        return _schrijf(writer)
    except Exception:  # noqa: BLE001 - fail-safe: het label zelf gaat altijd voor
        logger.exception("huisstijlvel_mislukt")
        return kaal_op_a5(label_pdf)


def kaal_op_a5(label_pdf: bytes) -> bytes:
    """Het label ongewijzigd midden op A5; lukt zelfs dat niet, dan het label zelf."""
    try:
        writer = PdfWriter()
        for pagina in PdfReader(BytesIO(label_pdf)).pages:
            vel = _leeg_vel()
            vel.merge_transformed_page(pagina, Transformation().translate(OX, OY))
            writer.add_page(vel)
        return _schrijf(writer)
    except Exception:  # noqa: BLE001
        logger.exception("kaal_op_a5_mislukt")
        return label_pdf


def _leeg_vel() -> PageObject:
    return PageObject.create_blank_page(width=A5_B, height=A5_H)


def _versieringslaag(versiering: bytes) -> bytes:
    """De PNG over het hele vel, geknipt tot de vrije vlakken (rand + eigen blok)."""
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=(A5_B, A5_H))
    pad = c.beginPath()
    pad.rect(0, 0, A5_B, A5_H)
    pad.rect(*label_rechthoek())  # gat: het label
    for vlak in vrije_vlakken():  # binnen het gat weer vrij: het eigen blok
        pad.rect(*vlak)
    c.clipPath(pad, stroke=0, fill=0, fillMode=FILL_EVEN_ODD)
    c.drawImage(ImageReader(BytesIO(versiering)), 0, 0, A5_B, A5_H, mask="auto")
    c.showPage()
    c.save()
    return buffer.getvalue()


def _schrijf(writer: PdfWriter) -> bytes:
    uit = BytesIO()
    writer.write(uit)
    return uit.getvalue()


def huisstijlvel_voor(label_pdf: bytes, zending: Any, versiering: bytes | None) -> bytes:
    """Voor een opgeslagen heen-zending; naam zoals op het label van de vervoerder."""
    from integrations.services.label_opmaak import huisstijl_van

    order = zending.order
    naam = order.shipping_name or (order.customer.name if order.customer else "")
    return huisstijlvel(
        label_pdf,
        stijl=huisstijl_van(zending.tenant),
        ontvanger=naam,
        ordernummer=order.order_number or "",
        versiering=versiering,
        opgemaakt=zending.opgemaakt,
    )
