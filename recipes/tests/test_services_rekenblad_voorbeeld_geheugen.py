"""Het voorbeeld van het receptscherm rekent in het geheugen (COMMIT_R14d, ADR-0028).

Geen INSERT, UPDATE of DELETE en geen logregel; minder query's dan de oude weg; een weigering
geeft dezelfde melding als opslaan. Wat niet in het geheugen kan (een nieuw ingrediënt, alleen
een nieuwe naam), gaat de oude weg en laat ook niets achter. De hele proefset loopt de rondgang
"voorbeeld = opgeslagen" in ``harnas/test_proefset_typen.py`` ("typen-voorbeeld").
"""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db import connection
from django.test.utils import CaptureQueriesContext

from core.models import ActivityLog, Tenant
from recipes.models import Ingredient
from recipes.services.recept_opslaan import sla_recept_op
from recipes.services.rekenblad_voorbeeld import _op_de_oude_weg, voorbeeld
from recipes.tests.harnas.hulp import staat
from recipes.tests.test_services_rekenblad_versie_geheugen import _schrijft
from recipes.tests.test_services_voorbeeld_geheugen import GeheugenBasis

D = Decimal


class VoorbeeldInHetGeheugenTests(GeheugenBasis):
    def test_voorbeeld_is_opgeslagen(self) -> None:
        recept = self.recept("10_voordeeg_pct_hoofd")
        structuur = self.structuur(recept, percentage=D("70"))
        productie = {"default_quantity": 3}

        blad = voorbeeld(recept, self.tenant, structuur, productie)

        self.gelijk(blad, self.opgeslagen(recept, structuur, productie))

    def test_geen_schrijfquery_geen_logregel_en_minder_queries(self) -> None:
        recept = self.recept("10_voordeeg_pct_hoofd")
        structuur = self.structuur(recept, percentage=D("70"))
        voor, logs = staat(recept), ActivityLog.objects.count()
        with CaptureQueriesContext(connection) as oud:
            _op_de_oude_weg(recept, self.tenant, structuur, None, None, (False, False))

        with CaptureQueriesContext(connection) as nieuw:
            voorbeeld(recept, self.tenant, structuur, None)

        self.assertEqual(_schrijft(nieuw.captured_queries), [])
        self.assertLess(len(nieuw.captured_queries), len(oud.captured_queries))
        self.assertEqual(staat(self.recept("10_voordeeg_pct_hoofd")), voor)
        self.assertEqual(ActivityLog.objects.count(), logs)

    def test_weigering_geeft_dezelfde_melding_als_opslaan(self) -> None:
        recept = self.recept("01_pct")
        for productie in ({"default_quantity": 0}, {"batch_g": D("0")}):
            with self.subTest(productie=productie):
                with self.assertRaises(ValidationError) as bij_voorbeeld:
                    voorbeeld(recept, self.tenant, None, productie)
                with self.assertRaises(ValidationError) as bij_opslaan:
                    sla_recept_op(
                        recept, self.tenant, None, productie, loaded_updated_at=recept.updated_at
                    )
                self.assertEqual(bij_voorbeeld.exception.messages, bij_opslaan.exception.messages)

    def test_nieuw_ingredient_rekent_mee_zonder_rij(self) -> None:
        recept = self.recept("01_pct")
        structuur = self.structuur(recept)
        regel = replace(
            structuur["ingredient_inputs"][-1],
            ingredient_name="V-Zonnepit",
            percentage=D("5"),
            amount_grams=None,
            is_flour=False,
            display_order=99,
        )
        structuur["ingredient_inputs"] = [*structuur["ingredient_inputs"], regel]
        logs = ActivityLog.objects.count()

        blad = voorbeeld(recept, self.tenant, structuur, None)

        rij = next(r for r in blad["regels"][f"0/{recept.pk}"] if r["naam"] == "V-Zonnepit")
        self.assertGreater(rij["gram"], 0)
        self.assertFalse(Ingredient.objects.filter(name="V-Zonnepit").exists())
        self.assertEqual(ActivityLog.objects.count(), logs)

    def test_ingredient_van_een_andere_bakkerij_wordt_niet_gekoppeld(self) -> None:
        ander = Tenant.objects.create(name="V-ander", slug="v-ander")
        vreemd = Ingredient.objects.create(tenant=ander, name="V-Vreemd")
        recept = self.recept("01_pct")
        structuur = self.structuur(recept)
        regel = replace(
            structuur["ingredient_inputs"][-1],
            ingredient_name="V-Vreemd",
            percentage=D("3"),
            amount_grams=None,
            is_flour=False,
            display_order=99,
        )
        structuur["ingredient_inputs"] = [*structuur["ingredient_inputs"], regel]

        blad = voorbeeld(recept, self.tenant, structuur, None)

        ids = {r["ingredient_id"] for rs in blad["regels"].values() for r in rs}
        self.assertNotIn(vreemd.pk, ids)

    def test_alleen_een_nieuwe_naam_toont_de_naam(self) -> None:
        recept = self.recept("01_pct")
        structuur = {**self.structuur(recept), "name": "V-andere naam"}

        blad = voorbeeld(recept, self.tenant, structuur, None)

        self.assertEqual(blad["uitkomst"]["recipe_name"], "V-andere naam")
