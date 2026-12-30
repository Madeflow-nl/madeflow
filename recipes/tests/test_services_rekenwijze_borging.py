"""De rekenwijze volgt de rijen op elk schrijfpad buiten de schermopslag (ADR-0027).

Koude blik 5 dec 2026: geen test toetste het veld na variant maken, koppelen, ontkoppelen,
dupliceren of een wijziging in de admin; valt de aanroep bij een merge weg, dan moet dit rood
worden.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.contrib.admin.sites import site

from core.test_base import MadeFlowTestCase
from recipes.models import Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze, leg_rekenwijze_vast
from recipes.services.recipe_basisdeeg import (
    convert_to_variant,
    link_basisdeeg,
    ontkoppel_basisdeeg,
)
from recipes.services.recipe_duplicate import duplicate_recipe
from recipes.services.rekenwijze_overzicht import herstelvoorstel, overzicht
from recipes.tests.harnas.vormen import bouw_vormen

D = Decimal


class RekenwijzeBorgingTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.vormen = bouw_vormen(self.tenant)
        for recept in Recipe.objects.filter(tenant=self.tenant):
            leg_rekenwijze_vast(recept)
        self.vormen = {naam: Recipe.objects.get(pk=r.pk) for naam, r in self.vormen.items()}

    def _klopt(self, recept: Recipe) -> None:
        recept.refresh_from_db()
        uitkomst = afgeleide_rekenwijze(recept)
        self.assertEqual(recept.rekenwijze, uitkomst.recept)
        koppels = list(
            RecipeComposition.objects.filter(parent_recipe=recept)
            .order_by("display_order", "pk")
            .values_list("rekenwijze", flat=True)
        )
        self.assertEqual(koppels, list(uitkomst.koppels))

    def test_variant_maken_legt_pct_en_rest_vast(self) -> None:
        recept = self.vormen["01_pct"]
        basis = Recipe.objects.get(tenant=self.tenant, name="K basisdeeg")
        convert_to_variant(recipe=recept, source_recipe=basis, user=self.user)
        self._klopt(recept)
        self.assertEqual(recept.rekenwijze, "pct")
        self.assertEqual(RecipeComposition.objects.get(parent_recipe=recept).rekenwijze, "rest")

    def test_basisdeeg_koppelen_en_ontkoppelen(self) -> None:
        recept = Recipe.objects.create(tenant=self.tenant, name="Nieuw op basis")
        basis = Recipe.objects.get(tenant=self.tenant, name="K basisdeeg")
        link_basisdeeg(recipe=recept, source_recipe=basis, user=self.user)
        self._klopt(recept)
        ontkoppel_basisdeeg(recipe=recept, user=self.user)
        self._klopt(recept)
        self.assertEqual(recept.rekenwijze, "pct")

    def test_dupliceren_neemt_de_rekenwijze_mee(self) -> None:
        for naam in ("10_voordeeg_pct_hoofd", "22_zakje", "36_variant_soaker_pct"):
            with self.subTest(vorm=naam):
                kopie = duplicate_recipe(self.vormen[naam], self.tenant)
                self._klopt(kopie)
                self.assertEqual(kopie.rekenwijze, self.vormen[naam].rekenwijze)
                self.assertNotEqual(kopie.rekenwijze, "")

    def test_admin_rekenwijze_is_alleen_lezen(self) -> None:
        # Sinds R11c schrijft de admin geen regels, koppels of rekenvelden meer (alleen tonen);
        # de opslagtests staan in test_admin_recept_alleen_lezen.py.
        model_admin: Any = site._registry[Recipe]
        self.assertIn("rekenwijze", model_admin.readonly_fields)

    def test_droogloop_gaat_door_bij_een_recept_dat_niet_op_te_slaan_is(self) -> None:
        kapot = Recipe.objects.create(tenant=self.tenant, name="AA kapot", input_mode="pct")
        bloem = RecipeIngredient.objects.filter(recipe=self.vormen["01_pct"], is_flour=True).first()
        assert bloem is not None
        RecipeIngredient.objects.create(
            recipe=kapot, ingredient=bloem.ingredient, percentage=D("80"), is_flour=True
        )
        water = RecipeIngredient.objects.filter(
            recipe=self.vormen["01_pct"], is_flour=False
        ).first()
        assert water is not None
        RecipeIngredient.objects.create(
            recipe=kapot, ingredient=water.ingredient, amount_grams=D("40"), display_order=1
        )
        voorstel = herstelvoorstel(kapot)
        self.assertIn("100", voorstel.fout)
        self.assertFalse(voorstel.lost_op)
        self.assertIn("AA kapot", [z.naam for z in overzicht(self.tenant).zonder])
