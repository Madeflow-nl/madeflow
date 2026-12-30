"""Het voorbeeld van een open proef in het geheugen (R14e): voorbeeld = na "proef opslaan".

De invoer komt op de stand van de proef (``basis_van_proef``) met dezelfde opslagcode als het
voorbeeld van een recept; geen INSERT, UPDATE of DELETE, geen logregel. Een kindproef die van live
afwijkt, getypte productgetallen en een nieuw ingrediënt gaan nog de oude weg (eigenaar R9c).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import ActivityLog
from products.models import Product
from recipes.services.recept_proef import bewaar_proef, categorie_van_proef, maak_proef
from recipes.services.rekenblad_voorbeeld import rekenblad_van_versie, voorbeeld_proef
from recipes.services.voorbeeld_geheugen import basis_van_proef
from recipes.tests.test_services_rekenblad_proef import ProefBasis
from recipes.tests.test_services_rekenblad_versie_geheugen import _schrijft


class VoorbeeldProefInHetGeheugenTests(ProefBasis):
    maxDiff = None

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="V-brood heel", recipe=self.brood, weight_grams=800
        )

    def _rondgang(self, proef: Any, structuur: Any, productie: Any = None) -> dict[str, Any]:
        """Voorbeeld zonder te schrijven, en daarna gelijk aan het rekenblad na proef opslaan."""
        logs = ActivityLog.objects.count()
        with CaptureQueriesContext(connection) as queries:
            blad = voorbeeld_proef(proef, structuur, productie)
        self.assertEqual(_schrijft(queries.captured_queries), [])
        self.assertEqual(ActivityLog.objects.count(), logs)
        bewaar_proef(proef, structuur, productie)
        proef.refresh_from_db()
        self.assertEqual(blad, rekenblad_van_versie(proef))
        return blad

    def test_nieuwe_proef_gelijk_aan_live(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        self.assertIsNone(basis_van_proef(proef))

        blad = self._rondgang(proef, self._structuur("75"), {"batch_g": Decimal("7000")})

        water = [r for r in blad["regels"][f"0/{self.brood.pk}"] if r["naam"] == "V-water"][0]
        self.assertAlmostEqual(water["percentage"], 75.0)

    def test_opgeslagen_proef_bouwt_voort_op_haar_eigen_stand(self) -> None:
        proef = maak_proef(self.brood, "meer water")
        bewaar_proef(
            proef,
            self._structuur("78"),
            {"batch_g": Decimal("7000")},
            producten=[{"product_id": self.product.pk, "weight_grams": 750}],
        )
        proef.refresh_from_db()
        self.assertIsNotNone(basis_van_proef(proef))

        blad = self._rondgang(proef, self._structuur("80"))

        water = [r for r in blad["regels"][f"0/{self.brood.pk}"] if r["naam"] == "V-water"][0]
        self.assertAlmostEqual(water["percentage"], 80.0)
        self.assertEqual(blad["producten"][0]["gewicht"], 750.0)  # uit de proef, niet live

    def test_alleen_productie_op_een_opgeslagen_proef(self) -> None:
        proef = maak_proef(self.brood, "zwaarder")
        bewaar_proef(proef, self._structuur("78"))
        proef.refresh_from_db()

        self._rondgang(proef, self._structuur("78"), {"batch_g": Decimal("7200")})

    def test_kindproef_en_nieuw_ingredient_gaan_de_oude_weg(self) -> None:
        proef = maak_proef(self.brood, "nattere desem")
        bewaar_proef(proef, self._structuur("70", desem_water="600"))
        proef.refresh_from_db()
        from recipes.services.calc.pas_toe.opslag import NietDroog

        with self.assertRaises(NietDroog):
            basis_van_proef(proef)
        # Via de oude weg rekent het voorbeeld nog steeds, en laat niets achter.
        blad = voorbeeld_proef(proef, self._structuur("75", extra="V-zout"), None)
        self.assertIn(f"0/{self.brood.pk}", blad["regels"])

    def test_nieuwe_categorie_weigert_zoals_proef_opslaan(self) -> None:
        proef = maak_proef(self.brood, "andere categorie")
        structuur = {**self._structuur("75"), "category_name": "Bestaat niet"}

        with self.assertRaises(ValidationError):
            categorie_van_proef(self.brood, structuur)
        with self.assertRaises(ValidationError):
            voorbeeld_proef(proef, structuur, None)
