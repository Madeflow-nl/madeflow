"""Maak de voorbeeldfixtures voor de recepten-import opnieuw: ``zaterdag.xlsx`` en ``kokos_makronen.jpg``.

Beide bestanden zijn verzonnen en bevatten geen recepten of gegevens van een bestaande
bakkerij. Het werkboek heeft de vorm van een bakkers-Excel: vier tabs, losse blokken met
bakkerspercentages en formules. De uitkomsten van de formules worden als gecachte waarde in
het bestand gezet, omdat de inlezer die waarde leest en niet zelf rekent.

Gebruik: ``python recipes/tests/fixtures/recepten_import/maak_fixtures.py``
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

from openpyxl import Workbook
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.utils.cell import coordinate_from_string
from openpyxl.worksheet.worksheet import Worksheet
from PIL import Image, ImageDraw

HIER = Path(__file__).resolve().parent

PRODUCTEN = [
    "wit desembrood", "donker desembrood", "zadenbrood", "rozijnenbrood", "grijsbrood",
    "roggebrood", "zemelenbrood", "spelt-eenkoornbrood", "stokbrood", "krentenbol",
    "kaasbroodje", "appelflap", "speculaas", "boterkoek", "notenbrood", "weekendbrood",
]  # fmt: skip
DAGEN = ["ma", "di", "wo", "do", "vr", "za"]
GOLDEN = HIER / "golden_zaterdag.json"


def _cel(kolom: int, rij: int) -> str:
    return f"{get_column_letter(kolom)}{rij}"


def _bestellingen(ws: Worksheet, uitkomsten: dict[str, float]) -> None:
    """Brede besteltabel: per product zes dagen, drie verkooppunten, met rij- en kolomtotalen."""
    ws.cell(row=1, column=1, value="Bestellingen week 47")
    ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=20)
    ws.cell(row=2, column=1, value="product")
    kolom = 2
    for punt in ("winkel", "markt", "bezorgen"):
        ws.cell(row=2, column=kolom, value=punt)
        ws.merge_cells(start_row=2, start_column=kolom, end_row=2, end_column=kolom + 5)
        for dag in DAGEN:
            ws.cell(row=3, column=kolom, value=dag)
            kolom += 1
    ws.cell(row=3, column=20, value="totaal")
    kolomsom = [0.0] * 18
    for index, naam in enumerate(PRODUCTEN):
        rij = 4 + index
        ws.cell(row=rij, column=1, value=naam)
        rijsom = 0.0
        for k in range(18):
            aantal = (index * 7 + k * 5) % 23 + 2
            ws.cell(row=rij, column=2 + k, value=aantal)
            rijsom += aantal
            kolomsom[k] += aantal
        ws.cell(row=rij, column=20, value=f"=SUM({_cel(2, rij)}:{_cel(19, rij)})")
        uitkomsten[_cel(20, rij)] = rijsom
    slot = 4 + len(PRODUCTEN)
    ws.cell(row=slot, column=1, value="totaal")
    for k in range(18):
        ws.cell(row=slot, column=2 + k, value=f"=SUM({_cel(2 + k, 4)}:{_cel(2 + k, slot - 1)})")
        uitkomsten[_cel(2 + k, slot)] = kolomsom[k]
    ws.cell(row=slot, column=20, value=f"=SUM({_cel(20, 4)}:{_cel(20, slot - 1)})")
    uitkomsten[_cel(20, slot)] = sum(kolomsom)


def _deegschema(ws: Worksheet, uitkomsten: dict[str, float]) -> None:
    """Zet elk recept uit de golden op het celbereik dat de golden zelf noemt (``source_cells``)."""
    golden = json.loads(GOLDEN.read_text())
    for blok in golden["recipes"] + golden["components"]:
        start = blok["source_cells"].split(":")[0]
        kolom, rij = coordinate_from_string(start)
        k = column_index_from_string(kolom)
        ws.cell(row=rij, column=k, value=blok["name"].lower())
        ws.merge_cells(start_row=rij, start_column=k, end_row=rij, end_column=k + 2)
        eerste = rij + 1
        for ingredient in blok["ingredients"]:
            rij += 1
            ws.cell(row=rij, column=k, value=ingredient["ingredient_name"])
            ws.cell(row=rij, column=k + 1, value=ingredient["percentage"])
        if blok.get("total_pct") is not None:
            rij += 1
            ws.cell(row=rij, column=k, value="totaal")
            ws.cell(
                row=rij, column=k + 1, value=f"=SUM({_cel(k + 1, eerste)}:{_cel(k + 1, rij - 1)})"
            )
            uitkomsten[_cel(k + 1, rij)] = blok["total_pct"]


def _werkboek() -> tuple[bytes, dict[str, dict[str, float]]]:
    """Bouw het werkboek en geef per tab de uitkomst van elke formulecel terug."""
    wb = Workbook()
    uitkomsten: dict[str, dict[str, float]] = {"Bestellingen": {}, "Deegschema": {}}

    ws = wb.active
    assert ws is not None
    ws.title = "Bestellingen"
    _bestellingen(ws, uitkomsten["Bestellingen"])

    bak = wb.create_sheet("Bak")
    bak.append(["oven", "product", "aantal", "minuten", "delen"])
    for index, naam in enumerate(PRODUCTEN):
        bak.append([index % 4 + 1, naam, (index * 7) % 23 + 2, 44, 2 + index % 2])

    _deegschema(wb.create_sheet("Deegschema"), uitkomsten["Deegschema"])

    particulier = wb.create_sheet("particulier")
    particulier.append(["klant", "product", "aantal"])
    for index in range(12):
        particulier.append([f"klant {index + 1}", PRODUCTEN[index % len(PRODUCTEN)], index % 3 + 1])

    wb.properties.creator = "MadeFlow voorbeeld"
    wb.properties.lastModifiedBy = "MadeFlow voorbeeld"
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue(), uitkomsten


_INLINE = re.compile(
    r'<c r="([A-Z]+[0-9]+)"([^>]*?) t="inlineStr"><is><t[^>]*>([^<]*)</t></is></c>'
)


def _zoals_excel(ruw: bytes, uitkomsten: dict[str, dict[str, float]]) -> bytes:
    """Maak het bestand gelijk aan wat Excel zelf schrijft.

    Twee dingen: teksten gaan naar ``xl/sharedStrings.xml`` (Excel schrijft geen losse tekst
    in de cel), en elke formulecel krijgt haar uitkomst als gecachte waarde.
    """
    tabs = ["Bestellingen", "Bak", "Deegschema", "particulier"]
    teksten: dict[str, int] = {}

    def _gedeeld(match: re.Match[str]) -> str:
        index = teksten.setdefault(match.group(3), len(teksten))
        return f'<c r="{match.group(1)}"{match.group(2)} t="s"><v>{index}</v></c>'

    bron = zipfile.ZipFile(io.BytesIO(ruw))
    bladen: dict[str, str] = {}
    for item in bron.infolist():
        match = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)
        if not match:
            continue
        xml = bron.read(item.filename).decode("utf-8")
        for cel, waarde in uitkomsten.get(tabs[int(match.group(1)) - 1], {}).items():
            getal = int(waarde) if float(waarde).is_integer() else waarde
            patroon = re.compile(rf'(<c r="{cel}"[^>]*>)(<f>[^<]*</f>)(<v\s*/>|<v></v>)?')
            xml, aantal = patroon.subn(rf"\g<1>\g<2><v>{getal}</v>", xml)
            if aantal != 1:
                raise RuntimeError(f"formulecel {cel} niet gevonden in {item.filename}")
        bladen[item.filename] = _INLINE.sub(_gedeeld, xml)

    gedeeld = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(teksten)}" uniqueCount="{len(teksten)}">'
        + "".join(f"<si><t>{tekst}</t></si>" for tekst in teksten)
        + "</sst>"
    )
    soort = "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"
    relatie = "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings"
    doel_buffer = io.BytesIO()
    with zipfile.ZipFile(doel_buffer, "w", zipfile.ZIP_DEFLATED) as doel:
        for item in bron.infolist():
            data = bron.read(item.filename)
            if item.filename in bladen:
                data = bladen[item.filename].encode("utf-8")
            elif item.filename == "[Content_Types].xml":
                data = data.replace(
                    b"</Types>",
                    f'<Override PartName="/xl/sharedStrings.xml" ContentType="{soort}"/></Types>'.encode(),
                )
            elif item.filename == "xl/_rels/workbook.xml.rels":
                data = data.replace(
                    b"</Relationships>",
                    f'<Relationship Id="rIdGedeeld" Type="{relatie}" Target="sharedStrings.xml"/>'
                    "</Relationships>".encode(),
                )
            doel.writestr(item, data)
        doel.writestr("xl/sharedStrings.xml", gedeeld)
    return doel_buffer.getvalue()


def _receptfoto() -> bytes:
    """Een vlak 'blad papier' met grijze regels: genoeg om als JPEG ingelezen te worden."""
    beeld = Image.new("RGB", (900, 1200), "#f6f1e7")
    teken = ImageDraw.Draw(beeld)
    teken.rectangle((60, 60, 840, 1140), fill="#fffdf8", outline="#d8cfbd", width=3)
    for regel in range(14):
        y = 160 + regel * 62
        teken.rectangle((120, y, 120 + 380 + (regel * 37) % 260, y + 14), fill="#b9b2a3")
    buffer = io.BytesIO()
    beeld.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def main() -> None:
    ruw, uitkomsten = _werkboek()
    (HIER / "zaterdag.xlsx").write_bytes(_zoals_excel(ruw, uitkomsten))
    (HIER / "kokos_makronen.jpg").write_bytes(_receptfoto())


if __name__ == "__main__":
    main()
