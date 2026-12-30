"""Verzend- en retourlabel in de huisstijl van de bakkerij (docs/features/verzendkoppeling.md).

Heen-label: standaard blijft het A6-label van MyParcel kaal. Met het huisstijllabel aan
(``label_huisstijlvel``) krijgt het vlak linksboven, waar MyParcel "Verzonden via MyParcel.nl", de
omschrijving en de afzender zet, een eigen blok (``_heenblok``): logo, bakkerijnaam, "Voor" met de
naam van de klant, een lijntje en de afzender. Barcode, adresvak, Franco, AVG en collo blijven.

Retour: een A4 dat de klant thuis print, met het MyParcel-label ongewijzigd in een knipkader.
Daarvoor hoeven we de opmaak van het retourlabel niet te kennen.

Fail-safe: lukt de opmaak niet, of wijkt de layout van MyParcel af van wat we kennen, dan blijft
het originele label staan. Een label mag nooit sneuvelen op de opmaak.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Any

from pypdf import PdfReader, PdfWriter, Transformation
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from core.logging import get_logger
from orders.pdf.fonts import FONT, FONT_BOLD

logger = get_logger(__name__)

MM = 72 / 25.4
SIER_MAP = Path(__file__).resolve().parent.parent / "label_sier"

# Ankers van het MyParcel-A6-label (PostNL), gemeten op drie echte labels (okt-nov 2026). MyParcel
# zet de inhoud als template (form XObject) gedraaid op de pagina; dit zijn de posities binnen
# dat template, in pt. Wijkt er één meer dan TOLERANTIE af, dan kennen we de layout niet en
# blijft het label zoals MyParcel het gaf.
ANKERS = {"POSTNL": (212.6, 218.3), "Franco": (354.3, 277.8)}
TOLERANTIE = 3.0
LIGGEND_B, LIGGEND_H = 420.94, 297.66  # A6 liggend in pt

# Vlakken die het eigen blok wit maakt (liggend, mm vanaf linksboven): de kopstrook tot vlak
# voor Franco, en links tot vlak boven de barcode (die begint op 72,7 mm) en vóór het adresvak.
WIT = ((0, 0, 118, 24), (0, 0, 71, 71.5))


@dataclass(frozen=True)
class Huisstijl:
    """Wat het label van de bakkerij nodig heeft; uit Tenant en BrandKit."""

    naam: str
    adres: str
    plaats: str
    website: str
    logo: bytes | None
    kleur: str  # goud: lijntje en versiering
    kleur_tekst_accent: str  # bakkerijnaam en "Voor"
    kleur_tekst: str
    kleur_zacht: str
    sier: str  # "" of "tak": alleen nog het retourvel


def huisstijl_van(tenant: Any) -> Huisstijl:
    from branding.models import BrandKit
    from branding.services_packbon import (
        get_packbon_logo,
        packbon_color_accent,
        packbon_color_text,
        packbon_color_text_accent,
    )

    kit = BrandKit.load(tenant)
    logo_veld = get_packbon_logo(tenant)
    logo = None
    if logo_veld:
        try:
            with logo_veld.open("rb") as bestand:
                logo = bestand.read()
        except OSError:
            logger.warning("label_logo_onleesbaar", tenant_id=tenant.pk)
    plaats = " ".join(d for d in (tenant.company_postcode, tenant.company_city) if d)
    return Huisstijl(
        naam=tenant.company_name or tenant.name,
        adres=tenant.company_address,
        plaats=plaats,
        website=tenant.get_shop_domain(),
        logo=logo,
        kleur=packbon_color_accent(kit),
        kleur_tekst_accent=packbon_color_text_accent(kit),
        kleur_tekst=packbon_color_text(kit),
        kleur_zacht=kit.get_effective_color("color_text_light"),
        sier=kit.label_sier,
    )


# --- heen-label -------------------------------------------------------------------------------


def _layout_bekend(pagina: Any) -> bool:
    gevonden: dict[str, tuple[float, float]] = {}

    def bezoek(tekst: str, cm: list[float], tm: list[float], *_: Any) -> None:
        woord = tekst.strip()
        if woord in ANKERS and woord not in gevonden:
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            gevonden[woord] = (x, y)

    pagina.extract_text(visitor_text=bezoek)
    return all(
        woord in gevonden
        and abs(gevonden[woord][0] - x) <= TOLERANTIE
        and abs(gevonden[woord][1] - y) <= TOLERANTIE
        for woord, (x, y) in ANKERS.items()
    )


def _heenblok(
    stijl: Huisstijl, ontvanger: str, ordernummer: str, breedte: float, hoogte: float
) -> bytes:
    """Laag op paginamaat (staand A6); getekend in de leesrichting (liggend)."""
    buffer = BytesIO()
    c = Canvas(buffer, pagesize=(breedte, hoogte))
    # Liggend (x, y) -> staand (y, hoogte - x): dezelfde draaiing als de inhoud van MyParcel.
    c.transform(0, -1, 1, 0, 0, hoogte)
    c.setFillColor(white)
    for x0, y0, x1, y1 in WIT:
        c.rect(x0 * MM, LIGGEND_H - y1 * MM, (x1 - x0) * MM, (y1 - y0) * MM, stroke=0, fill=1)
    as_x = 35.5 * MM
    y = LIGGEND_H - 4 * MM
    if stijl.logo:
        y -= 14 * MM
        _logo(c, stijl.logo, as_x, y, 14 * MM)
    y -= 5.5 * MM
    _caps(c, stijl.naam, as_x, y, 6.5, stijl.kleur_tekst_accent)
    if ontvanger:
        y -= 7 * MM
        _caps(c, "Voor", as_x, y, 5.5, stijl.kleur_tekst_accent)
        y -= 6.5 * MM
        _gecentreerd(
            c,
            ontvanger[:28],
            as_x,
            y,
            FONT_BOLD,
            _naamgrootte(c, ontvanger[:28]),
            stijl.kleur_tekst,
        )
    y -= 4 * MM
    c.setStrokeColor(HexColor(stijl.kleur))
    c.setLineWidth(0.4 * MM)
    c.line(as_x - 6 * MM, y, as_x + 6 * MM, y)
    regels = [f"Afzender: {stijl.adres}".strip() if stijl.adres else "Afzender:", stijl.plaats]
    if ordernummer:
        regels[-1] = f"{stijl.plaats} · #{ordernummer}" if stijl.plaats else f"#{ordernummer}"
    for regel in regels:
        y -= 3.4 * MM
        _gecentreerd(c, regel, as_x, y, FONT, 6, stijl.kleur_zacht)
    c.showPage()
    c.save()
    return buffer.getvalue()


def _naamgrootte(c: Canvas, naam: str) -> float:
    """Groot, maar altijd binnen de kolom van 60 mm."""
    grootte = 14.0
    while grootte > 8 and c.stringWidth(naam, FONT_BOLD, grootte) > 60 * MM:
        grootte -= 0.5
    return grootte


# --- retourvel --------------------------------------------------------------------------------


def retourvel_voor(pdf: bytes, retour: Any) -> bytes:
    """Retourvel voor een retour: wat er terug gaat staat erop, zoals in de mail."""
    regels = [
        f"{regel.aantal}x {regel.orderregel.product.name}"
        for regel in retour.regels.select_related("orderregel__product")
    ]
    return retourvel(
        pdf, tenant=retour.tenant, ordernummer=retour.order.order_number or "", regels=regels
    )


def retourvel(pdf: bytes, *, tenant: Any, ordernummer: str, regels: list[str]) -> bytes:
    """A4 met kop, het label in een knipkader, drie stappen en wat er terug gaat.

    Het label wordt 1:1 geplaatst (nooit geschaald: de barcode moet scanbaar blijven). Lukt het
    niet, dan het originele label.
    """
    try:
        label = PdfReader(BytesIO(pdf)).pages[0]
        lb, lh, draai = liggend(float(label.mediabox.width), float(label.mediabox.height))
        a4b, a4h = A4
        lx = (a4b - lb) / 2
        ly = a4h - 76 * MM - lh
        vel = PdfReader(
            BytesIO(_retourachtergrond(huisstijl_van(tenant), ordernummer, regels, lx, ly, lb, lh))
        )
        # Eerst aan de writer hangen, dan samenvoegen: pypdf 7 weigert merge op een pagina
        # die nog bij een reader hoort (DeprecationError; dan viel dit terug op het kale label).
        writer = PdfWriter()
        pagina = writer.add_page(vel.pages[0])
        plaats = Transformation()
        if draai:
            # staand vel met gedraaide inhoud: kwartslag linksom, dan staat de tekst rechtop
            plaats = plaats.rotate(90).translate(lb, 0)
        pagina.merge_transformed_page(label, plaats.translate(lx, ly))
        uit = BytesIO()
        writer.write(uit)
        return uit.getvalue()
    except Exception:  # noqa: BLE001 - fail-safe: het label zelf gaat altijd voor
        logger.exception("retourvel_mislukt", tenant_id=tenant.pk)
        return pdf


def liggend(breedte: float, hoogte: float) -> tuple[float, float, bool]:
    """Maat van het label in de leesrichting, en of het gedraaid moet.

    MyParcel levert een staand A6 met de inhoud een kwartslag gedraaid (zie ``ANKERS``); op het
    A4 hoort het liggend, zodat de klant het leest zoals het op de doos komt.
    """
    if hoogte > breedte:
        return hoogte, breedte, True
    return breedte, hoogte, False


STAPPEN = (
    ("Inpakken", "Doe de producten goed verpakt in een doos."),
    ("Uitknippen en plakken", "Knip het label langs de stippellijn uit en plak het op de doos."),
    (
        "Inleveren",
        "Breng het pakket naar een PostNL-punt. Zodra het bij ons is, betalen we je terug.",
    ),
)


def _retourachtergrond(
    stijl: Huisstijl,
    ordernummer: str,
    regels: list[str],
    lx: float,
    ly: float,
    lb: float,
    lh: float,
) -> bytes:
    buffer = BytesIO()
    breedte, hoogte = A4
    c = Canvas(buffer, pagesize=A4)
    as_x = breedte / 2
    y = hoogte - 16 * MM
    if stijl.logo:
        y -= 17 * MM
        _logo(c, stijl.logo, as_x, y, 17 * MM)
    y -= 6 * MM
    _caps(c, stijl.naam, as_x, y, 7.5, stijl.kleur_tekst_accent)
    y -= 10 * MM
    _gecentreerd(c, "Je retourlabel", as_x, y, FONT_BOLD, 20, stijl.kleur_tekst)
    y -= 5 * MM
    c.setStrokeColor(HexColor(stijl.kleur))
    c.setLineWidth(0.4 * MM)
    c.line(as_x - 7 * MM, y, as_x + 7 * MM, y)
    kop = "Lever het pakket binnen 14 dagen in"
    if ordernummer:
        kop = f"Bestelling #{ordernummer} · lever het pakket binnen 14 dagen in"
    y -= 6 * MM
    _gecentreerd(c, kop, as_x, y, FONT, 8.5, stijl.kleur_zacht)
    afzender = " · ".join(
        d for d in (", ".join(d for d in (stijl.adres, stijl.plaats) if d), stijl.website) if d
    )
    if afzender:
        y -= 4.5 * MM
        _gecentreerd(c, afzender, as_x, y, FONT, 8.5, stijl.kleur_zacht)
    # knipkader 3 mm rond het label
    c.setStrokeColor(HexColor("#b9ab78"))
    c.setLineWidth(0.35 * MM)
    c.setDash(2 * MM, 1.2 * MM)
    c.rect(lx - 3 * MM, ly - 3 * MM, lb + 6 * MM, lh + 6 * MM, stroke=1, fill=0)
    c.setDash()
    # drie stappen
    kolom = 148 * MM / 3
    links = (breedte - 148 * MM) / 2
    top = ly - 15 * MM
    for i, (titel, uitleg) in enumerate(STAPPEN):
        x = links + i * kolom
        c.setFillColor(HexColor(stijl.kleur_tekst_accent))
        c.setFont(FONT_BOLD, 15)
        c.drawString(x, top, str(i + 1))
        c.setFillColor(HexColor(stijl.kleur_tekst))
        c.setFont(FONT_BOLD, 9)
        c.drawString(x, top - 6.5 * MM, titel)
        _alinea(c, uitleg, x, top - 11 * MM, kolom - 7 * MM, FONT, 7.8, stijl.kleur_zacht)
    if regels:
        y = top - 33 * MM
        c.setStrokeColor(HexColor("#e6dcc0"))
        c.setLineWidth(0.3 * MM)
        c.line(links, y + 5 * MM, links + 148 * MM, y + 5 * MM)
        tekst = "Je stuurt terug: " + ", ".join(regels)
        _alinea(c, tekst, links, y, 148 * MM, FONT, 7.8, stijl.kleur_zacht)
    if stijl.sier == "tak":
        _teken_svg(c, SIER_MAP / "tak-a4.svg", 0, 0, breedte, 60 * MM, stijl.kleur)
    c.showPage()
    c.save()
    return buffer.getvalue()


# --- tekenhulpen ------------------------------------------------------------------------------


def _logo(c: Canvas, logo: bytes, as_x: float, y: float, h: float) -> None:
    beeld = ImageReader(BytesIO(logo))
    bw, bh = beeld.getSize()
    w = h * bw / bh
    c.drawImage(beeld, as_x - w / 2, y, width=w, height=h, mask="auto")


def _caps(c: Canvas, tekst: str, as_x: float, y: float, grootte: float, kleur: str) -> None:
    tekst = tekst.upper()
    spatie = grootte * 0.22
    w = c.stringWidth(tekst, FONT_BOLD, grootte) + spatie * (len(tekst) - 1)
    t = c.beginText(as_x - w / 2, y)
    t.setFont(FONT_BOLD, grootte)
    t.setCharSpace(spatie)
    t.setFillColor(HexColor(kleur))
    t.textOut(tekst)
    t.setCharSpace(0)  # anders lekt de spatiëring naar de tekst die hierna komt
    c.drawText(t)


def _gecentreerd(
    c: Canvas, tekst: str, as_x: float, y: float, font: str, grootte: float, kleur: str
) -> None:
    c.setFillColor(HexColor(kleur))
    c.setFont(font, grootte)
    c.drawCentredString(as_x, y, tekst)


def _alinea(
    c: Canvas, tekst: str, x: float, y: float, breedte: float, font: str, grootte: float, kleur: str
) -> None:
    c.setFillColor(HexColor(kleur))
    c.setFont(font, grootte)
    regel = ""
    for woord in tekst.split():
        proef = f"{regel} {woord}".strip()
        if regel and c.stringWidth(proef, font, grootte) > breedte:
            c.drawString(x, y, regel)
            y -= grootte * 1.55
            regel = woord
        else:
            regel = proef
    if regel:
        c.drawString(x, y, regel)


_GETAL = r"-?\d+(?:\.\d+)?"


def _teken_svg(
    c: Canvas, pad: Path, x: float, y: float, breedte: float, hoogte: float, kleur: str
) -> None:
    """Tekent onze eigen tak-SVG (alleen path M/L/C/Z en circle) als vector.

    Geen algemene SVG-lezer: de bestanden komen uit docs/mockups/verzendlabel/ en gebruiken
    alleen deze vormen. Alle kleur wordt de goudkleur van de bakkerij.
    """
    svg = pad.read_text()
    vb = [float(v) for v in re.search(r'viewBox="([^"]+)"', svg).group(1).split()]  # type: ignore[union-attr]
    schaal = min(breedte / vb[2], hoogte / vb[3])
    c.saveState()
    c.translate(x, y + hoogte)
    c.scale(schaal, -schaal)
    c.translate(-vb[0], -vb[1])
    c.setFillColor(HexColor(kleur))
    c.setStrokeColor(HexColor(kleur))
    for element in re.finditer(r"<(path|circle)\b([^>]*)/?>", svg):
        attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', element.group(2)))
        if element.group(1) == "circle":
            c.circle(float(attrs["cx"]), float(attrs["cy"]), float(attrs["r"]), stroke=0, fill=1)
            continue
        p = c.beginPath()
        for cmd, getallen in re.findall(r"([MLCZ])([^MLCZ]*)", attrs["d"]):
            n = [float(v) for v in re.findall(_GETAL, getallen)]
            if cmd == "M":
                p.moveTo(n[0], n[1])
            elif cmd == "L":
                for i in range(0, len(n), 2):
                    p.lineTo(n[i], n[i + 1])
            elif cmd == "C":
                for i in range(0, len(n), 6):
                    p.curveTo(*n[i : i + 6])
            else:
                p.close()
        if attrs.get("fill", "") == "none":
            c.setLineWidth(float(attrs.get("stroke-width", "1")))
            c.drawPath(p, stroke=1, fill=0)
        else:
            c.drawPath(p, stroke=0, fill=1)
    c.restoreState()
