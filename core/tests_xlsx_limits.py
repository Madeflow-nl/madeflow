"""Kleine synthetische grensgevallen; geen stresspayloads of database nodig."""

from __future__ import annotations

import io
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

from django.test import SimpleTestCase

from core.xlsx_limits import XlsxError, validate_xlsx_bytes

_NS = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'


def _archive(
    xml: str = f"<worksheet {_NS}/>", *, duplicate: bool = False, alias: bool = False
) -> bytes:
    output = io.BytesIO()
    rel_ns = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    sheet = '<sheet name="Een" sheetId="1" r:id="r1"/>'
    if alias:
        sheet += '<sheet name="Twee" sheetId="2" r:id="r1"/>'
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, data in {
            "[Content_Types].xml": "<Types/>",
            "_rels/.rels": "<Relationships/>",
            "xl/workbook.xml": f'<workbook {_NS} xmlns:r="{rel_ns}"><sheets>{sheet}</sheets></workbook>',
            "xl/_rels/workbook.xml.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            f'<Relationship Id="r1" Type="{rel_ns}/worksheet" Target="worksheets/sheet1.xml"/></Relationships>',
            "xl/worksheets/sheet1.xml": xml,
        }.items():
            archive.writestr(name, data)
        if duplicate:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                archive.writestr("xl/workbook.xml", "<workbook/>")
    return output.getvalue()


class XlsxLimitsTests(SimpleTestCase):
    def test_bestaande_bakkerswerkmap_past_binnen_grenzen(self) -> None:
        fixture = (
            Path(__file__).resolve().parent.parent
            / "recipes/tests/fixtures/recepten_import/zaterdag.xlsx"
        )
        validate_xlsx_bytes(fixture.read_bytes())

    def test_dtd_ook_zonder_entity_wordt_geweigerd(self) -> None:
        for xml in (
            "<!DOCTYPE worksheet><worksheet/>",
            '<!DOCTYPE worksheet [<!ENTITY a "x">]><worksheet>&a;</worksheet>',
        ):
            with self.subTest(xml=xml), self.assertRaises(XlsxError):
                validate_xlsx_bytes(_archive(xml))

    def test_xml_fout_zip_prefix_en_dubbele_entries_geweigerd(self) -> None:
        for raw in (_archive("<worksheet>"), b"PK" + b"\0" * 32, _archive(duplicate=True)):
            with self.subTest(raw=raw[:10]), self.assertRaises(XlsxError):
                validate_xlsx_bytes(raw)

    def test_sparse_cel_en_merge_stoppen_voor_workbookallocatie(self) -> None:
        for body in (
            '<c r="A10001"/>',
            '<c r="DY1"/>',
            '<mergeCells><mergeCell ref="A1:DX10000"/></mergeCells>',
        ):
            with self.subTest(body=body), self.assertRaises(XlsxError):
                validate_xlsx_bytes(_archive(f"<worksheet {_NS}>{body}</worksheet>"))

    def test_uitpakgrenzen_met_kleine_fixture(self) -> None:
        raw = _archive("<worksheet>" + " " * 200 + "</worksheet>")
        for name, limit in (
            ("MAX_INPUT_BYTES", 10),
            ("MAX_MEMBERS", 3),
            ("MAX_MEMBER_BYTES", 100),
            ("MAX_EXPANDED_BYTES", 100),
        ):
            with (
                self.subTest(name=name),
                patch("core.xlsx_limits." + name, limit),
                self.assertRaises(XlsxError),
            ):
                validate_xlsx_bytes(raw)

    def test_xml_diepte_en_nodebudget_begrensd(self) -> None:
        for name, limit in (("MAX_XML_DEPTH", 2), ("MAX_XML_NODES", 3)):
            with (
                self.subTest(name=name),
                patch("core.xlsx_limits." + name, limit),
                self.assertRaises(XlsxError),
            ):
                validate_xlsx_bytes(_archive("<a><b><c><d/></c></b></a>"))

    def test_celrechthoek_is_begrensd(self) -> None:
        raw = _archive(f'<worksheet {_NS}><c r="C3"/></worksheet>')
        with patch("core.xlsx_limits.MAX_CELLS", 8), self.assertRaises(XlsxError):
            validate_xlsx_bytes(raw)

    def test_hyperlink_en_comment_bereik_blijven_binnen_celbudget(self) -> None:
        for tag in ("hyperlink", "comment"):
            with (
                self.subTest(tag=tag),
                patch("core.xlsx_limits.MAX_CELLS", 4),
                self.assertRaises(XlsxError),
            ):
                validate_xlsx_bytes(_archive(f'<worksheet {_NS}><{tag} ref="A1:C3"/></worksheet>'))

    def test_onbekende_rowchildren_kunnen_geen_cellen_aanmaken(self) -> None:
        raw = _archive(
            f'<worksheet {_NS}><sheetData><row r="1"><vreemd r="F1"/></row></sheetData></worksheet>'
        )
        with self.assertRaises(XlsxError):
            validate_xlsx_bytes(raw)

    def test_werkblad_alias_kan_het_celbudget_niet_vermenigvuldigen(self) -> None:
        raw = _archive(
            f'<worksheet {_NS}><sheetData><row r="1"><c r="C1"/></row></sheetData></worksheet>',
            alias=True,
        )
        with self.assertRaises(XlsxError):
            validate_xlsx_bytes(raw)

    def test_worksheet_part_heeft_echte_worksheet_root(self) -> None:
        with self.assertRaises(XlsxError):
            validate_xlsx_bytes(_archive(f'<anders {_NS}><row r="1"><c r="C1"/></row></anders>'))
