"""DeurQueryForm: querystring van de deuren (docs/features/twee-deuren.md)."""

from __future__ import annotations

from django.test import SimpleTestCase

from shop.forms_deur import DeurQueryForm


class DeurQueryFormTests(SimpleTestCase):
    def test_geldige_code_en_kies(self) -> None:
        uit = DeurQueryForm({"code": "WELKOMHOEKJE", "kies": "1"}).schoon()
        self.assertEqual(uit["code"], "WELKOMHOEKJE")
        self.assertTrue(uit["kies"])

    def test_ongeldige_code_valt_weg(self) -> None:
        uit = DeurQueryForm({"code": "https://evil.example/"}).schoon()
        self.assertEqual(uit["code"], "")
        self.assertFalse(uit["kies"])

    def test_leeg(self) -> None:
        self.assertEqual(
            DeurQueryForm({}).schoon(),
            {
                "code": "",
                "kies": False,
                "brood": False,
                "product": None,
                "variant": None,
                "categorie": "",
            },
        )

    def test_product_en_categorie(self) -> None:
        uit = DeurQueryForm({"product": "935", "categorie": "koffie-korenschoof"}).schoon()
        self.assertEqual(uit["product"], 935)
        self.assertEqual(uit["categorie"], "koffie-korenschoof")

    def test_slechte_code_laat_product_staan(self) -> None:
        uit = DeurQueryForm({"product": "935", "code": "a b"}).schoon()
        self.assertEqual((uit["product"], uit["code"]), (935, ""))
        self.assertIsNone(DeurQueryForm({"product": "x"}).schoon()["product"])
        self.assertEqual(DeurQueryForm({"categorie": "<a>"}).schoon()["categorie"], "")

    def test_variant_alleen_als_positief_getal(self) -> None:
        self.assertEqual(DeurQueryForm({"product": "935", "variant": "12"}).schoon()["variant"], 12)
        self.assertIsNone(DeurQueryForm({"variant": "0"}).schoon()["variant"])
        self.assertIsNone(DeurQueryForm({"variant": "x"}).schoon()["variant"])
