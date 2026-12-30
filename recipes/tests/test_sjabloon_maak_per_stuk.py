"""COMMIT_R16b: het blok "Wat maak je per keer" vraagt per stuk niet meer naar het stuksgewicht."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase

_MAAK = Path(settings.BASE_DIR) / "templates" / "recipes" / "detail" / "_maak.html"


class MaakSjabloonPerStukTests(SimpleTestCase):
    def setUp(self) -> None:
        self.bron = _MAAK.read_text(encoding="utf-8")

    def test_geen_stukvraag_en_geen_rekenmaatveld(self) -> None:
        self.assertNotIn("Hoe zwaar is één stuk?", self.bron)
        self.assertNotIn("rd-maak-rekenmaat", self.bron)
        self.assertNotIn("finalWeight", self.bron)

    def test_kolom_stuks_alleen_per_batch_en_geen_losse_regel(self) -> None:
        # Fixronde klikproef 9 dec, punt 7: "Uit deze batch: ..." stond per product onder de lijst
        # (Bekijken) en boven de tabel met dezelfde cijfers (wijzigen). Eindproef 9 dec (productowner
        # "4a"): per stuk is er geen batch, dus de kolom Stuks staat alleen per batch.
        self.assertNotIn("maakUitDezeBatch", self.bron)
        self.assertIn(
            '<th scope="col" class="rd-batch__num" x-show="maakStuksKolom()">'
            '{% translate "Stuks" %}</th>',
            self.bron,
        )
        cel = self.bron.index('data-label="{% translate "Stuks" %}"')
        self.assertIn('x-show="maakStuksKolom()"', self.bron[cel - 200 : cel])

    def test_voordeeg_heeft_geen_eigen_blok_zit_in(self) -> None:
        # Punt 7: de band bovenin en de zijbalk "Gebruikt in" zeggen het al.
        self.assertNotIn("batchkopZitIn", self.bron)
        self.assertNotIn("Een voordeeg heeft geen stuks.", self.bron)

    def test_zonder_product_blijven_de_bestaande_noten(self) -> None:
        self.assertIn("Een product koppel je na het opslaan.", self.bron)
        self.assertIn("Nog geen product gekoppeld", self.bron)

    def test_product_koppelen_opent_een_nieuw_product_met_dit_recept(self) -> None:
        # Klikproef 9 dec: de knop ging naar de productenlijst; nu het nieuwe-productformulier met
        # ?recept=<id> (vooraf ingevuld, products.tests_recept_vooraf).
        self.assertNotIn("products:list", self.bron)
        self.assertEqual(
            self.bron.count(":href=\"'{% url 'products:create' %}?recept=' + recipeId\""), 2
        )
