"""Het rekenblad van een versie of proef rekent op een stand in het geheugen (COMMIT_R14d).

Eerst zette de oude weg (``versie_op_de_oude_weg``) de snapshot in de live tabellen en draaide de transactie terug.
Nu: dezelfde getallen (ook de regel-ids en de productgetallen van de versie), zonder één
INSERT, UPDATE of DELETE, en met minder query's.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext

from products.models import Product
from recipes.services.recept_proef import bewaar_proef, maak_proef
from recipes.services.recept_versie_dag import versie_op_de_oude_weg
from recipes.services.rekenblad import rekenblad
from recipes.services.rekenblad_voorbeeld import met_in_gebruik, rekenblad_van_versie
from recipes.tests.test_services_rekenblad_proef import ProefBasis


def _oude_weg(versie: Any) -> dict[str, Any]:
    """Het rekenblad zoals vóór R14d: herstellen in de tabellen, rekenen, terugdraaien."""
    from recipes.models import Recipe

    def reken() -> dict[str, Any]:
        return rekenblad(Recipe.objects.select_related("tenant").get(pk=versie.recipe_id))

    return met_in_gebruik(versie_op_de_oude_weg(versie, reken), versie)


def _schrijft(queries: list[dict[str, Any]]) -> list[str]:
    return [
        q["sql"]
        for q in queries
        if q["sql"].lstrip().upper().startswith(("INSERT", "UPDATE", "DELETE"))
    ]


class RekenbladVanVersieInHetGeheugenTests(ProefBasis):
    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            tenant=self.tenant, name="V-brood heel", recipe=self.brood, weight_grams=800
        )

    def _proef(self) -> Any:
        proef = maak_proef(self.brood, "meer water")
        bewaar_proef(
            proef,
            self._structuur("78", desem_water="600"),
            {"batch_g": Decimal("7000")},
            producten=[{"product_id": self.product.pk, "weight_grams": 750}],
        )
        return proef

    def test_proef_met_kindproef_geeft_dezelfde_getallen_als_herstellen(self) -> None:
        proef = self._proef()

        self.assertEqual(rekenblad_van_versie(proef), _oude_weg(proef))

    def test_regels_houden_het_id_van_de_rij_die_het_detail_toont(self) -> None:
        proef = self._proef()

        blad = rekenblad_van_versie(proef)

        ids = {r["regel_id"] for r in blad["regels"][f"0/{self.brood.pk}"]}
        live = set(self.brood.recipe_ingredients.values_list("pk", flat=True))
        self.assertEqual(ids, live)

    def test_productgetallen_komen_uit_de_versie(self) -> None:
        proef = self._proef()

        rij = next(
            r for r in rekenblad_van_versie(proef)["producten"] if r["id"] == self.product.pk
        )

        self.assertEqual(rij["gewicht"], 750.0)
        self.product.refresh_from_db()
        self.assertEqual(self.product.weight_grams, 800)

    def test_geen_schrijfquery_en_minder_queries_dan_herstellen(self) -> None:
        proef = self._proef()
        with CaptureQueriesContext(connection) as oud:
            _oude_weg(proef)

        with CaptureQueriesContext(connection) as nieuw:
            rekenblad_van_versie(proef)

        self.assertEqual(_schrijft(nieuw.captured_queries), [])
        self.assertLess(len(nieuw.captured_queries), len(oud.captured_queries))

    def test_versie_in_gebruik_rekent_op_de_tabellen(self) -> None:
        from recipes.services.recept_proef import versie_in_gebruik

        versie = versie_in_gebruik(self.brood)

        self.assertEqual(rekenblad_van_versie(versie), rekenblad(self.brood))

    def test_niet_eenduidig_deeg_rekent_op_de_oude_weg(self) -> None:
        # Een leeg deeg is ook op de snapshot niet eenduidig (eigenaar R7c): de terugval.
        self.desem.recipe_ingredients.all().delete()
        self.brood.recipe_ingredients.all().delete()
        proef = maak_proef(self.brood, "leeg")

        self.assertEqual(rekenblad_van_versie(proef), _oude_weg(proef))

    def test_met_getallen_is_een_kopie_en_laat_hele_batches_zonder_veld_staan(self) -> None:
        from recipes.services.rekenblad_producten import met_getallen

        kopie = met_getallen(self.product, {"weight_grams": 750, "stuks_per_batch": 4})

        self.assertEqual((kopie.weight_grams, kopie.stuks_per_batch), (750, 4))
        self.assertEqual(kopie.hele_batches, self.product.hele_batches)
        self.assertEqual(self.product.weight_grams, 800)
        self.assertIs(met_getallen(self.product, None), self.product)
