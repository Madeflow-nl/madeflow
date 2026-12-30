"""Een regel van een subrecept en een subrecept weg als getypte wijziging (COMMIT_R9c):
``recept_getypt`` met ``kindregel`` (``ZetKindregel``) en ``verwijder_koppel``; een eigen
subrecept dat gedeeld is weigert live met de melding van de tak (sinds O3a geen terugval meer).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.core.exceptions import ValidationError

from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.batch_vullen import vul_batch_g
from recipes.services.recept_getypt import (
    kinderen_van,
    sla_getypt_op,
    voorbeeld_getypt,
)
from recipes.services.rekenblad import rekenblad
from recipes.tests.harnas.hulp import staat
from recipes.tests.test_services_recept_versie import VersieBasis

D = Decimal


def _w(
    veld: str, sleutel: Any = "", waarde: Any = None, eenheid: str = "", **extra: Any
) -> dict[str, Any]:
    return {"veld": veld, "sleutel": str(sleutel), "waarde": waarde, "eenheid": eenheid, **extra}


def _regels(blad: dict[str, Any], recept: Recipe, ouder: int = 0) -> dict[str, dict[str, Any]]:
    return {r["naam"]: r for r in blad["regels"][f"{ouder}/{recept.pk}"]}


class KindBasis(VersieBasis):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.receptversies_aan = True
        self.tenant.save(update_fields=["receptversies_aan"])
        # De desem met eigen regels, één ouder (het brood): een kindregel kan.
        RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.bloem,
            percentage=D("100"),
            amount_grams=D("500"),
            is_flour=True,
        )
        self.desemwater = RecipeIngredient.objects.create(
            recipe=self.desem,
            ingredient=self.water,
            percentage=D("100"),
            amount_grams=D("500"),
            display_order=1,
        )
        vul_batch_g(self.desem)
        self.desem.refresh_from_db()
        self.brood.refresh_from_db()

    def _met_desembatch(self) -> None:
        """Een desem met een eigen batch: alleen dan kan de lijst een regel ervan zetten."""
        Recipe.objects.filter(pk=self.desem.pk).update(batch_g=D("1000"))
        self.desem.refresh_from_db()
        self.brood.refresh_from_db()


class KindregelTests(KindBasis):
    def test_kindregel_live_zet_het_subrecept_en_het_koppel_volgt(self) -> None:
        self._met_desembatch()
        getypt = [_w("kindregel", self.desemwater.pk, "80", "pct", kind=self.desem.pk)]
        self.assertEqual(kinderen_van(getypt), [self.desem.pk])
        voorbeeld = voorbeeld_getypt(self.brood, self.tenant, getypt)
        sla_getypt_op(self.brood, self.tenant, getypt, loaded_updated_at=self.brood.updated_at)
        self.desemwater.refresh_from_db()
        self.assertEqual(self.desemwater.percentage, D("80"))
        self.assertEqual(rekenblad(self.brood)["regels"], voorbeeld["regels"])

    def test_kindregel_in_gram_komt_terug_in_de_ouder(self) -> None:
        self._met_desembatch()
        blad = rekenblad(self.brood)
        kind = _regels(blad, self.desem, self.brood.pk)
        nu = D(str(kind["V-water"]["gram"]))
        getypt = [_w("kindregel", self.desemwater.pk, str(nu + 50), "g", kind=self.desem.pk)]
        voorbeeld = voorbeeld_getypt(self.brood, self.tenant, getypt)
        na = _regels(voorbeeld, self.desem, self.brood.pk)["V-water"]["gram"]
        self.assertAlmostEqual(na, float(nu + 50), places=1)
        # De eigen regels van het brood blijven, op de cent: ze zijn niet getypt, en de sluitpost
        # die de som van de afgeronde regels op de batch houdt (``_standaardbatch``) kan een regel
        # 0,01 g verschuiven (2666,99 -> 2667,00 sinds verlies een percentage van het deeg is).
        # Het getypte gewicht hierboven blijft exact.
        self.assertAlmostEqual(
            _regels(voorbeeld, self.brood)["V-water"]["gram"],
            _regels(blad, self.brood)["V-water"]["gram"],
            delta=0.0101,
        )

    def test_ongewijzigd_subrecept_wordt_niet_geschreven(self) -> None:
        RecipeComposition.objects.filter(parent_recipe=self.brood).update(display_order=0)
        Recipe.objects.filter(pk=self.desem.pk).update(batch_g=None)
        voor = staat(self.desem)
        getypt = [_w("regel", self.waterregel.pk, "72", "pct")]
        sla_getypt_op(
            self.brood,
            self.tenant,
            getypt,
            loaded_updated_at=Recipe.objects.get(pk=self.brood.pk).updated_at,
        )
        self.assertEqual(staat(self.desem), voor)

    def test_procentsubrecept_zonder_batch_rekent_op_zijn_gewicht_en_houdt_hem_leeg(self) -> None:
        getypt = [_w("kindregel", self.desemwater.pk, "80", "pct", kind=self.desem.pk)]
        voorbeeld = voorbeeld_getypt(self.brood, self.tenant, getypt)
        sla_getypt_op(self.brood, self.tenant, getypt, loaded_updated_at=self.brood.updated_at)
        self.desem.refresh_from_db()
        self.assertIsNone(self.desem.batch_g)
        self.assertEqual(
            Recipe.objects.get(pk=self.desem.pk)
            .recipe_ingredients.get(pk=self.desemwater.pk)
            .percentage,
            D("80"),
        )
        self.assertEqual(rekenblad(self.brood)["regels"], voorbeeld["regels"])

    def test_gedeeld_weigert_live_met_de_melding_vreemd_kind_ongeldig(self) -> None:
        """Sinds O3a geen terugval meer: live weigert een gedeeld subrecept met de melding van de
        tak (het scherm laat het daar ook niet typen); in een proef kan het (zie
        test_kindregel_erbij_eraf.py)."""
        getypt = [_w("kindregel", self.desemwater.pk, "80", "pct", kind=self.desem.pk)]
        ander = Recipe.objects.create(tenant=self.tenant, name="V-ander")
        RecipeComposition.objects.create(
            parent_recipe=ander,
            child_recipe=self.desem,
            role="voorbereiding",
            amount_grams=D("100"),
        )
        with self.assertRaises(ValidationError) as gedeeld:
            voorbeeld_getypt(self.brood, self.tenant, getypt)
        self.assertIn("ook in een ander recept", " ".join(gedeeld.exception.messages))
        vreemd = [_w("kindregel", self.desemwater.pk, "80", "pct", kind=ander.pk)]
        with self.assertRaises(ValidationError) as fout:
            voorbeeld_getypt(self.brood, self.tenant, vreemd)

    def test_subrecept_weg(self) -> None:
        koppel = RecipeComposition.objects.get(parent_recipe=self.brood)
        getypt = [_w("verwijder_koppel", koppel.pk)]
        voorbeeld = voorbeeld_getypt(self.brood, self.tenant, getypt)
        self.assertNotIn(f"{self.brood.pk}/{self.desem.pk}", voorbeeld["regels"])
        sla_getypt_op(self.brood, self.tenant, getypt, loaded_updated_at=self.brood.updated_at)
        self.assertFalse(RecipeComposition.objects.filter(parent_recipe=self.brood).exists())
        self.assertTrue(Recipe.objects.filter(pk=self.desem.pk).exists())

    def test_subrecept_weg_na_een_kindregel_wijzigt_het_subrecept_niet(self) -> None:
        """Koude blik 7f7b4953d, M6: water in de desem gewijzigd, daarna het kruisje op de desem.
        De desem werd losgekoppeld én gewijzigd, ook voor andere recepten die hem gebruiken."""
        self._met_desembatch()
        koppel = RecipeComposition.objects.get(parent_recipe=self.brood)
        voor = staat(self.desem)
        getypt = [
            _w("kindregel", self.desemwater.pk, "550", "g", kind=self.desem.pk),
            _w("verwijder_koppel", koppel.pk),
        ]
        sla_getypt_op(self.brood, self.tenant, getypt, loaded_updated_at=self.brood.updated_at)
        self.assertFalse(RecipeComposition.objects.filter(parent_recipe=self.brood).exists())
        self.assertEqual(staat(self.desem), voor)
