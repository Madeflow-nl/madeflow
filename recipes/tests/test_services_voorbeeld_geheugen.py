"""De opslag van het receptscherm in het geheugen (COMMIT_R14d, ADR-0028).

Rondgang: de stand en de producten van ``structuur_droog``/``productie_droog``, doorgerekend door
``rekenblad``, zijn wat ``sla_recept_op`` daarna bewaart en het rekenblad dan toont, op 0,01 g.
Zonder één INSERT, UPDATE of DELETE. Wat alleen de oude weg kan, is ``NietDroog``.
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any

from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.test_base import MadeFlowTestCase
from products.models import Product
from recipes.models import Recipe
from recipes.services.calc.pas_toe.opslag import NietDroog
from recipes.services.calc.rekenwijze import leg_rekenwijze_vast
from recipes.services.calc.stand import Stand
from recipes.services.productgewicht import kies_hele_batches
from recipes.services.recept_opslaan import sla_recept_op
from recipes.services.rekenblad import rekenblad
from recipes.services.voorbeeld_geheugen import getallen_van, productie_droog, structuur_droog
from recipes.tests.harnas.vormen import bouw_vormen
from recipes.tests.test_services_opslag_ongewijzigd import invoer
from recipes.tests.test_services_rekenblad_versie_geheugen import _schrijft

D = Decimal


def gram(blad: dict[str, Any]) -> dict[str, float]:
    return {
        f"{sleutel}/{r['naam']}/{i}": r["gram"] or 0.0
        for sleutel, regels in blad["regels"].items()
        for i, r in enumerate(regels)
    }


class GeheugenBasis(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)

    def recept(self, naam: str) -> Recipe:
        gevonden: Recipe = Recipe.objects.select_related("tenant").get(pk=self.vormen[naam].pk)
        return gevonden

    def structuur(self, recept: Recipe, **water: Any) -> dict[str, Any]:
        regels, koppels = invoer(recept)
        regels = [replace(r, **water) if r.ingredient_name == "Water" else r for r in regels]
        return {
            "name": recept.name,
            "ingredient_inputs": regels,
            "component_inputs": koppels or None,
            "input_mode": recept.input_mode,
            "prep_time_hours": recept.prep_time_hours,
            "weiger_zonder_hoeveelheid": True,
        }

    def opgeslagen(
        self, recept: Recipe, structuur: dict[str, Any] | None, productie: dict[str, Any] | None
    ) -> dict[str, Any]:
        sla_recept_op(
            recept, self.tenant, structuur, productie, loaded_updated_at=recept.updated_at
        )
        return rekenblad(Recipe.objects.select_related("tenant").get(pk=recept.pk))

    def gelijk(self, a: dict[str, Any], b: dict[str, Any]) -> None:
        ga, gb = gram(a), gram(b)
        self.assertEqual(set(ga), set(gb))
        for sleutel, waarde in ga.items():
            self.assertAlmostEqual(waarde, gb[sleutel], delta=0.01, msg=sleutel)
        self.assertEqual(
            (a["doel"], a["eenduidig"], a["per_batch"]), (b["doel"], b["eenduidig"], b["per_batch"])
        )


def droog(
    recept: Recipe, tenant: Any, structuur: dict[str, Any] | None, productie: dict[str, Any] | None
) -> dict[str, Any]:
    """Zoals het voorbeeld: eerst de structuur, dan de productie, dan het rekenblad."""
    stand: Stand | None = None
    producten = None
    if structuur:
        stand, producten = structuur_droog(recept, tenant, structuur)
    if productie:
        stand, producten = productie_droog(recept, stand, producten, productie, (False, False))
    return rekenblad(
        recept,
        {recept.pk: stand} if stand is not None else None,
        getallen_van(producten) if producten else None,
    )


class OpslagInHetGeheugenTests(GeheugenBasis):
    def test_rondgang_geheugen_is_opgeslagen(self) -> None:
        for naam, water, productie in (
            ("01_pct", {"percentage": D("72")}, {"default_quantity": 7}),
            ("03_gram_zonder_pct", {"amount_grams": D("4000")}, None),
            ("10_voordeeg_pct_hoofd", {"percentage": D("70")}, {"production_loss": D("4")}),
            ("16_genest", {"percentage": D("68")}, None),
            ("01_pct", None, {"batch_g": D("8800")}),
        ):
            with self.subTest(vorm=naam, productie=productie):
                recept = self.recept(naam)
                structuur = self.structuur(recept, **water) if water else None
                with CaptureQueriesContext(connection) as queries:
                    blad = droog(recept, self.tenant, structuur, productie)

                self.assertEqual(_schrijft(queries.captured_queries), [])
                self.gelijk(blad, self.opgeslagen(recept, structuur, productie))

    def test_productgewicht_volgt_per_batch_zoals_de_opslag(self) -> None:
        recept = self.recept("01_pct")
        sla_recept_op(
            recept, self.tenant, None, {"batch_invoer": True}, loaded_updated_at=recept.updated_at
        )
        recept = self.recept("01_pct")
        product = Product.objects.create(
            tenant=self.tenant, name="V-heel", recipe=recept, weight_grams=None, stuks_per_batch=2
        )
        kies_hele_batches(product, recept)  # zoals koppelen (R14a)
        productie = {"production_loss": (recept.production_loss or D("0")) + 3}

        _, producten = productie_droog(recept, None, None, productie, (False, False))
        getallen = getallen_van(producten)[product.pk]
        self.opgeslagen(recept, None, productie)

        product.refresh_from_db()
        # Een leeg gewicht wordt gevuld, een ingevuld gewicht blijft staan (productowner 10 dec 2026).
        self.assertIsNotNone(product.weight_grams)
        self.assertEqual(getallen["weight_grams"], product.weight_grams)

    def test_niet_droog(self) -> None:
        recept = self.recept("01_pct")
        nieuw = {**self.structuur(recept)}
        nieuw["ingredient_inputs"] = [
            *nieuw["ingredient_inputs"],
            replace(nieuw["ingredient_inputs"][-1], ingredient_name="V-Lijnzaad", display_order=9),
        ]
        for naam, structuur in (
            ("nieuw ingrediënt", nieuw),
            ("alleen de naam", {**self.structuur(recept), "name": "V-andere naam"}),
            ("subrecept gewijzigd", {**self.structuur(recept), "modified_child_recipes": [{}]}),
        ):
            with self.subTest(naam), self.assertRaises(NietDroog):
                structuur_droog(recept, self.tenant, structuur)
