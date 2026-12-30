"""Werkvel behoudt letterlijke namen bij familie- en losse tabellen."""

from datetime import date
from io import BytesIO

from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from production.pdfs.bereiding_v2_werkvel import generate_werkvel_pdf
from production.pdfs.bereiding_v2_werkvel_header import _strip_widths
from production.pdfs.order_matrix import build_order_matrix_pdf_response
from production.tests.test_bereiding_v2_werkvel import _dagkaart, _family, _product


class ProductionPlainTextTests(MadeFlowTestCase):
    def test_vrije_tekst_in_kop_product_ingredient_en_totalen(self) -> None:
        for name in ("Test <b>naam</b>", "Test <b>naam", "Test & Zoon"):
            for count in (1, 2):
                with self.subTest(name=name, count=count):
                    family = _family("Deeg", [_product(name, 1, 500, 500) for _ in range(count)])
                    family.sections[0].ingredients[0].name = name
                    ctx = _dagkaart([family])
                    ctx.bakery_name = name
                    ctx.ingredient_groups[0].ingredients[0].name = name
                    result = generate_werkvel_pdf(ctx, [family], self.tenant)
                    text = " ".join(p.extract_text() for p in PdfReader(BytesIO(result.pdf)).pages)
                    self.assertGreaterEqual(
                        "".join(text.split()).count("".join(name.split())), count + 3
                    )

    def test_gespatieerde_sectietekst_behoudt_letterlijke_tekens(self) -> None:
        name = "Deeg <b> & vers"
        family = _family(name, [_product("Brood", 1, 500, 500), _product("Bol", 1, 500, 500)])
        family.sections[0].prep_notes = "Koel <b> & rustig"
        result = generate_werkvel_pdf(_dagkaart([family]), [family], self.tenant)
        text = "".join(
            "".join(p.extract_text() for p in PdfReader(BytesIO(result.pdf)).pages).split()
        )
        self.assertIn("DEEG<B>&VERS", text)
        self.assertIn("KOEL<B>&RUSTIG", text)

    def test_entities_veranderen_totalenkolombreedte_niet(self) -> None:
        plain = [("A", "Test & Zoon " * 8), ("B", "Andere naam " * 8)]
        escaped = [("A", "Test &amp; Zoon " * 8), plain[1]]
        self.assertEqual(_strip_widths(plain, 400), _strip_widths(escaped, 400))

    def test_ordermatrix_product_sku_en_table_tekst(self) -> None:
        name = "Brood <b> & vers"
        sku = "A<b>1"
        customer = "Klant <b> & Zoon"
        matrix = {
            "products": [{"id": 1, "name": name, "sku": sku}],
            "groups": [
                {"location_name": "Winkel", "rows": [{"label": customer, "quantities": {1: 2}}]}
            ],
            "total_row": {"quantities": {1: 2}},
        }
        response = build_order_matrix_pdf_response(
            matrix, date(2026, 5, 8), date(2026, 5, 8), tenant=self.tenant
        )
        text = "".join(
            "".join(p.extract_text() for p in PdfReader(BytesIO(response.content)).pages).split()
        )
        for value in (name, sku, customer):
            self.assertIn("".join(value.split()), text)
