"""Een verzonnen MyParcel-achtig label voor het voorbeeld op de instellingenkaart.

Staand A6 met de inhoud als template een kwartslag gedraaid, met "POSTNL" en "Franco" op de
gemeten ``ANKERS``: zo herkent ``_layout_bekend`` het en krijgt het voorbeeld dezelfde opmaak als
een echt label. Geen klantgegevens: naam en adres zijn verzonnen, de barcode is decoratief.
"""

from __future__ import annotations

from io import BytesIO

from reportlab.pdfgen.canvas import Canvas

from integrations.services.label_opmaak import ANKERS, LIGGEND_B, LIGGEND_H, MM

VOORBEELD_ONTVANGER = "Jan Jansen"


def voorbeeldlabel() -> bytes:
    # audit: geen gebruikersactie - tekent alleen een verzonnen label in het geheugen
    buffer = BytesIO()
    breedte, hoogte = LIGGEND_H, LIGGEND_B  # staand A6
    c = Canvas(buffer, pagesize=(breedte, hoogte))
    # het template is liggend: zonder eigen BBox knipt reportlab het af op de staande paginamaat
    c.beginForm("TPL0", 0, 0, LIGGEND_B, LIGGEND_H)
    c.setFont("Helvetica", 9)
    c.drawString(147.4, 277.8, "Verzonden via MyParcel.nl")
    c.drawString(*ANKERS["Franco"], "Franco")
    c.drawString(*ANKERS["POSTNL"], "POSTNL")
    c.rect(ANKERS["Franco"][0] - 3 * MM, ANKERS["Franco"][1] - 3 * MM, 22 * MM, 9 * MM)
    c.rect(ANKERS["POSTNL"][0] - 3 * MM, 120, 66 * MM, 32 * MM)
    c.setFont("Helvetica", 11)
    for i, regel in enumerate((VOORBEELD_ONTVANGER, "Voorbeeldstraat 1", "1234 AB VOORBEELD")):
        c.drawString(ANKERS["POSTNL"][0], 200 - i * 14, regel)
    x = 20.0
    for i in range(70):  # decoratieve barcode, geen echte code
        w = 1.2 if i % 3 else 2.6
        c.rect(x, 32, w, 58, stroke=0, fill=1)
        x += w + 1.6
    c.setFont("Helvetica", 9)
    c.drawString(136.1, 19.9, "*3SVOORBEELD0000*")
    c.endForm()
    c.transform(0, -1, 1, 0, 0, hoogte)
    c.doForm("TPL0")
    c.showPage()
    c.save()
    return buffer.getvalue()


def sjabloon_png() -> bytes:
    """Staand A5 met waar de versiering wel en niet mag komen; uit dezelfde vlakken als het vel."""
    # audit: geen gebruikersactie - tekent alleen een vast sjabloon in het geheugen
    import pypdfium2 as pdfium
    from reportlab.lib.colors import Color, HexColor

    from integrations.services.label_huisstijlvel import (
        A5_B,
        A5_H,
        label_rechthoek,
        vrije_vlakken,
    )

    buffer = BytesIO()
    c = Canvas(buffer, pagesize=(A5_B, A5_H))
    vrij = Color(0.8, 0.74, 0.51, alpha=0.25)
    c.setFillColor(vrij)
    c.rect(0, 0, A5_B, A5_H, stroke=0, fill=1)
    x, y, b, h = label_rechthoek()
    c.setFillColor(HexColor("#ffffff"))
    c.rect(x, y, b, h, stroke=0, fill=1)
    c.setFillColor(Color(0.85, 0.2, 0.2, alpha=0.35))
    c.rect(x, y, b, h, stroke=0, fill=1)
    for vlak in vrije_vlakken():
        c.setFillColor(HexColor("#ffffff"))
        c.rect(*vlak, stroke=0, fill=1)
        c.setFillColor(vrij)
        c.rect(*vlak, stroke=0, fill=1)
    c.setStrokeColor(HexColor("#555555"))
    c.setDash(4, 3)
    c.rect(x, y, b, h, stroke=1, fill=0)
    c.setDash()
    c.setFillColor(HexColor("#333333"))
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(A5_B / 2, A5_H - 30, "Rand: hier mag je versiering")
    c.drawCentredString(x + b * 0.3, y + h * 0.3, "PostNL-deel")
    c.setFont("Helvetica", 8)
    c.drawCentredString(x + b * 0.3, y + h * 0.3 - 11, "blijft altijd wit")
    blok = vrije_vlakken()[1]
    c.drawCentredString(blok[0] + blok[2] / 2, blok[1] + blok[3] / 2, "Eigen blok: mag")
    c.setFont("Helvetica", 7)
    c.drawCentredString(A5_B / 2, 14, "Staand A5 (148 x 210 mm), PNG met transparante achtergrond")
    c.showPage()
    c.save()
    pagina = pdfium.PdfDocument(buffer.getvalue())[0]
    beeld = pagina.render(scale=1240 / A5_H).to_pil()
    uit = BytesIO()
    beeld.save(uit, format="PNG", optimize=True)
    return uit.getvalue()
