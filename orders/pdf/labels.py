"""Verzendlabels op A4, 4 per vel (docs/features/verzendkoppeling.md, besluit 5 okt 2026).

De vervoerder levert één label op A6; MadeFlow zet ze in een 2 x 2-raster op een
gewone A4 (gewone printer). Volgorde: linksboven, rechtsboven, linksonder, rechtsonder.
"""

from __future__ import annotations

from io import BytesIO

from pypdf import PageObject, PdfReader, PdfWriter, Transformation

A4_BREEDTE = 595.2756
A4_HOOGTE = 841.8898
PER_VEL = 4


def _plaats(vel: PageObject, label: PageObject, positie: int) -> None:
    """Schaal het label naar een kwart A4 en zet het in kwadrant ``positie`` (0..3)."""
    vak_b, vak_h = A4_BREEDTE / 2, A4_HOOGTE / 2
    breedte = float(label.mediabox.width)
    hoogte = float(label.mediabox.height)
    schaal = min(vak_b / breedte, vak_h / hoogte)
    x = (positie % 2) * vak_b + (vak_b - breedte * schaal) / 2
    y = (1 - positie // 2) * vak_h + (vak_h - hoogte * schaal) / 2
    vel.merge_transformed_page(label, Transformation().scale(schaal).translate(x, y))


def labels_op_a4(labels: list[bytes]) -> bytes:
    """Alle labels op A4-vellen, 4 per vel.

    Elke pagina is een label: een zending van meer pakketten (multi collo) levert
    een PDF met een pagina per pakket, die komen allemaal op het vel.
    """
    if not labels:
        raise ValueError("Geen labels om te printen.")
    writer = PdfWriter()
    vel: PageObject | None = None
    paginas = [pagina for label_pdf in labels for pagina in PdfReader(BytesIO(label_pdf)).pages]
    for nummer, pagina in enumerate(paginas):
        if nummer % PER_VEL == 0:
            vel = writer.add_blank_page(width=A4_BREEDTE, height=A4_HOOGTE)
        assert vel is not None
        _plaats(vel, pagina, nummer % PER_VEL)
    uit = BytesIO()
    writer.write(uit)
    return uit.getvalue()
