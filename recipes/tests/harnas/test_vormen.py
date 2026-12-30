"""De vormenbibliotheek bouwt en elk recept rekent."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen, lees_internet


class VormenbibliotheekTests(MadeFlowTestCase):
    def test_de_37_vormen_bouwen_en_rekenen(self) -> None:
        vormen = bouw_vormen(self.tenant)
        self.assertEqual(len(vormen), 37)
        for naam, recept in vormen.items():
            with self.subTest(vorm=naam):
                self.assertGreater(sum(productie(recept).values()), 0)

    def test_de_internetrecepten_bouwen_en_rekenen(self) -> None:
        recepten = bouw_internet(self.tenant)
        self.assertEqual(len(recepten), 41)
        for naam, recept in recepten.items():
            with self.subTest(recept=naam):
                self.assertGreater(sum(productie(recept).values()), 0)

    def test_elk_internetrecept_heeft_een_bron_en_alleen_hoeveelheden(self) -> None:
        toegestaan = {"naam", "bron_url", "velden", "regels", "koppels", "getypt"}
        producten = 0
        for rec in lees_internet():
            with self.subTest(recept=rec["naam"]):
                self.assertTrue(str(rec["bron_url"]).startswith("https://"))
                self.assertLessEqual(set(rec), toegestaan)
                producten += "getypt" in rec
        self.assertEqual(producten, 20)
