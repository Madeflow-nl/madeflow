"""Bouwstenen van het bereidingsoverzicht die geen renderer nodig hebben.

Gewicht-formatting, de categorie-labels van de afweeglijst, en de rij-builder
die van een receptfamilie een tabel-inhoud maakt. Alle functionele invarianten
van een familieblok zitten hier: de vaste kolommen (ook lege cellen blijven
staan), de volgorde sectie, verwijzingen omhoog, ingredienten, subtotaal,
verwijzingen omlaag, en het totaal links.

Deze module kent geen paginaformaat, geen kleuren en geen tenant. Wie hem
aanroept levert de tekststijlen; wat eruit komt is een lijst rijen plus een
lijst rijtypes waarmee de aanroeper zijn eigen opmaak kan hangen.
"""

from __future__ import annotations

from decimal import Decimal

from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import Paragraph

from orders.pdf._escape import para_text
from production.dataclasses import ProductFamily
from recipes.services.recipe_calc import decimaal, format_weight


def fmt_weight(weight: Decimal | None) -> str:
    """Format gewicht of retourneer lege string voor None/0."""
    if weight is None or weight == 0:
        return ""
    return format_weight(weight)


def compact_weight(weight_g: int) -> str:
    """Korter formaat voor product-headers: '6×750g' / '6×1kg' / '1×1063g'.

    Kilo's alleen als dat niets afrondt (1250 → '1,25kg'); anders de grammen
    (1063 → '1063g'), zodat 1250 en 1251 g op het werkvel te onderscheiden zijn.
    """
    if weight_g >= 1000 and weight_g % 10 == 0:
        kg = weight_g / 1000
        txt = f"{kg:.2f}".rstrip("0").rstrip(".")
        return f"{decimaal(txt)}kg"
    return f"{weight_g}g"


CATEGORY_LABELS = {
    "bloem": "Bloem / Meel",
    "vloeistof": "Vloeistof",
    "vet": "Vet",
    "zout": "Zout",
    "gist_desem": "Gist & desem",
    "overig": "Overig",
}


def spaced(txt: str) -> str:
    """Letter-spacing à la factuur: &nbsp; tussen letters voor smallcaps-effect."""
    return "&nbsp;".join(para_text(char) for char in txt.upper())


def build_family_rows(
    family: ProductFamily, s: dict[str, ParagraphStyle]
) -> tuple[list[list[object]], list[str]]:
    """Rijen + row_types voor de family-tabel.

    Rij 0: header (INGREDIËNT | TOTAAL | productnamen...)
    Rij 1: product qty onder de namen (leeg | leeg | 6 × 750g | ...)
    Daarna per sectie: section-header + ↑refs + ingredients + subtotaal + ↓refs
    """
    n = len(family.products)
    rows: list[list[object]] = []
    row_types: list[str] = ["header", "qty"]

    header_row: list[object] = [
        Paragraph(spaced("Ingrediënt"), s["col_l"]),
        Paragraph(spaced("Totaal"), s["col_r"]),
    ]
    for p in family.products:
        header_row.append(Paragraph(para_text(p.product_name), s["pn"]))
    rows.append(header_row)

    qty_row: list[object] = ["", ""]
    for p in family.products:
        qty_row.append(Paragraph(f"{p.quantity} × {compact_weight(p.weight_g)}", s["pq"]))
    rows.append(qty_row)

    for section in family.sections:
        voorb = [r for r in section.child_refs if r.role != "afwerking"]
        afw = [r for r in section.child_refs if r.role == "afwerking"]

        sec_text = section.label
        if section.prep_notes:
            sec_text = f"{section.label}  ·  {section.prep_notes}"
        sec_row: list[object] = [Paragraph(spaced(sec_text), s["sec"]), "", *([""] * n)]
        rows.append(sec_row)
        row_types.append("section")

        for ref in voorb:
            cells: list[object] = [
                Paragraph(f"↑ {para_text(ref.label)}", s["ref"]),
                fmt_weight(ref.total),
            ]
            for i in range(n):
                w = ref.weights[i] if i < len(ref.weights) else None
                cells.append(fmt_weight(w))
            rows.append(cells)
            row_types.append("ref")

        for ing in section.ingredients:
            cells = [Paragraph(para_text(ing.name), s["ing"]), fmt_weight(ing.total)]
            for i in range(n):
                w = ing.weights_per_product[i] if i < len(ing.weights_per_product) else None
                cells.append(fmt_weight(w))
            rows.append(cells)
            row_types.append("ing")

        sub_row: list[object] = [Paragraph(spaced("Subtotaal"), s["sub"]), ""]
        grand = Decimal("0")
        for i in range(n):
            w = (
                section.subtotal_per_product[i]
                if i < len(section.subtotal_per_product)
                else Decimal("0")
            )
            sub_row.append(fmt_weight(w))
            if w > 0:
                grand += w
        sub_row[1] = fmt_weight(grand) if grand > 0 else ""
        rows.append(sub_row)
        row_types.append("sub")

        for ref in afw:
            cells = [Paragraph(f"↓ {para_text(ref.label)}", s["ref"]), fmt_weight(ref.total)]
            for i in range(n):
                w = ref.weights[i] if i < len(ref.weights) else None
                cells.append(fmt_weight(w))
            rows.append(cells)
            row_types.append("ref_down")

    return rows, row_types
