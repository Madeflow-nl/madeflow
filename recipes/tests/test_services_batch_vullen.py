"""``Recipe.batch_g`` vullen (COMMIT_R3): helper, datamigratie 0051, commando ``vul`` en de
bevroren kopie in 0031. Alleen verzonnen recepten (het harnas)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from importlib import import_module
from io import StringIO
from unittest.mock import patch

from django.apps import apps as global_apps
from django.core.management import CommandError, call_command

from core.models import ActivityLog
from core.test_base import TwoTenantTestCase
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.calc.batch_vullen import (
    batch_van_het_scherm,
    opgeslagen_uitkomst,
    vul_bakkerij,
    vul_batch_g,
)
from recipes.services.calc.bereken import batch_som
from recipes.services.calc.rekenwijze import afgeleide_rekenwijze, leg_rekenwijze_vast
from recipes.tests.harnas.hulp import productie
from recipes.tests.harnas.k_vormen import bouw_k_vormen
from recipes.tests.harnas.vormen import bouw_internet, bouw_vormen

_0051 = import_module("recipes.migrations.0051_batch_g_vullen")
_0031 = import_module("recipes.migrations.0031_backfill_component_pct")


def som_scherm(recept: Recipe) -> Decimal:
    """De som van wat het scherm vóór R5 toonde (de batch van de opgeslagen getallen), zonder een
    subrecept onder een koppel zonder hoeveelheid (R5: dat telt ``pas_toe`` ook niet mee)."""
    leeg = frozenset(
        RecipeComposition.objects.filter(percentage=None, amount_grams=None)
        .exclude(role=ComponentRole.BASISDEEG)
        .values_list("parent_recipe_id", "child_recipe_id")
    )
    som = batch_som(opgeslagen_uitkomst(recept), leeg)
    return som.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class BatchVullenTests(TwoTenantTestCase):
    def _harnas(self) -> dict[str, Recipe]:
        recepten = {
            **bouw_vormen(self.tenant),
            **bouw_internet(self.tenant),
            **bouw_k_vormen(self.tenant),
        }
        for recept in recepten.values():
            leg_rekenwijze_vast(recept)
        return recepten

    def _batches(self) -> dict[int, Decimal | None]:
        return dict(Recipe.objects.values_list("pk", "batch_g"))

    def test_migratie_vult_de_batch_van_het_scherm_herhaalbaar_en_terug(self) -> None:
        recepten = self._harnas()
        leeg = Recipe.objects.create(tenant=self.tenant, name="Zonder regels")
        voor = {naam: productie(r) for naam, r in recepten.items()}
        _0051.vul(global_apps, None)
        for naam, recept in recepten.items():
            with self.subTest(vorm=naam):
                recept.refresh_from_db()
                verwacht = som_scherm(recept) if batch_van_het_scherm(recept) else None
                self.assertEqual(recept.batch_g, verwacht)
                # Niets aan wat iemand afweegt verandert.
                self.assertEqual(productie(recept), voor[naam])
        leeg.refresh_from_db()
        self.assertIsNone(leeg.batch_g)
        eerst = self._batches()
        _0051.vul(global_apps, None)
        self.assertEqual(self._batches(), eerst)
        _0051.leeg(global_apps, None)
        self.assertFalse(Recipe.objects.exclude(batch_g=None).exists())

    def test_migratie_vult_een_lege_rekenwijze_alleen_als_het_deeg_eenduidig_is(self) -> None:
        self._harnas()
        Recipe.objects.update(rekenwijze="")
        RecipeComposition.objects.update(rekenwijze="")
        _0051.vul(global_apps, None)
        for recept in Recipe.objects.filter(tenant=self.tenant).exclude(name="K11 variant"):
            # K11 (basisdeeg zonder meel, vorm 6): sinds R7c eenduidig, niet voor de bevroren
            # regel van 0051; de omzetting per vorm (``recept_rekenweg omzetten``) vult hem.
            with self.subTest(recept=recept.name):
                verwacht = afgeleide_rekenwijze(recept)
                self.assertEqual(recept.rekenwijze, verwacht.recept)
                koppels = RecipeComposition.objects.filter(parent_recipe=recept).order_by(
                    "display_order", "pk"
                )
                if verwacht.recept:
                    self.assertEqual(tuple(k.rekenwijze for k in koppels), tuple(verwacht.koppels))

    def test_fout_in_een_recept_stopt_met_de_recept_id(self) -> None:
        bouw_vormen(self.tenant)
        with (
            patch(
                "recipes.services.calc.batch_vullen.batch_van_het_scherm",
                side_effect=ValueError("kring"),
            ),
            self.assertRaisesRegex(RuntimeError, r"mislukt voor recept \d+"),
        ):
            _0051.vul(global_apps, None)

    def test_vul_batch_g_alleen_leeg_of_afwijkend(self) -> None:
        recept = bouw_vormen(self.tenant)["01_pct"]
        self.assertTrue(vul_batch_g(recept))
        juist = recept.batch_g
        self.assertFalse(vul_batch_g(recept))
        Recipe.objects.filter(pk=recept.pk).update(batch_g=Decimal("1"))
        recept.refresh_from_db()
        self.assertFalse(vul_batch_g(recept))
        # Sinds R6e rekent het scherm op ``batch_g`` (de brug in ``rekenblad``): een gezette batch
        # wijkt dus niet meer af van het scherm; alleen een lege wordt gevuld.
        self.assertFalse(vul_batch_g(recept, alleen_afwijkend=True))
        Recipe.objects.filter(pk=recept.pk).update(batch_g=None)
        recept.refresh_from_db()
        self.assertTrue(vul_batch_g(recept))
        self.assertEqual(recept.batch_g, juist)

    def test_vul_bakkerij_schrijft_alleen_in_die_bakkerij_met_audit(self) -> None:
        eigen = bouw_vormen(self.tenant)["01_pct"]
        bloem = Ingredient.objects.create(tenant=self.other_tenant, name="Andere bloem")
        ander = Recipe.objects.create(
            tenant=self.other_tenant, name="Ander", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=ander, ingredient=bloem, percentage=100, is_flour=True
        )
        self.assertIn(eigen.pk, vul_bakkerij(self.tenant))
        ander.refresh_from_db()
        self.assertIsNone(ander.batch_g)
        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="recipe_batch_g_filled", target_id=eigen.pk
            ).exists()
        )

    def test_commando_vul_vraagt_een_bakkerij(self) -> None:
        with self.assertRaises(CommandError):
            call_command("recept_rekenweg", "vul", stdout=StringIO())
        with self.assertRaisesMessage(CommandError, "Onbekende bakkerij"):
            call_command("recept_rekenweg", "vul", "--tenant", "bestaat-niet", stdout=StringIO())
        recept = bouw_vormen(self.tenant)["01_pct"]
        uit = StringIO()
        call_command("recept_rekenweg", "vul", "--tenant", self.tenant.slug, stdout=uit)
        recept.refresh_from_db()
        self.assertIsNotNone(recept.batch_g)
        self.assertIn("batch_g gevuld", uit.getvalue())

    def test_0031_importeert_de_live_afleiding_niet_meer(self) -> None:
        with patch(
            "recipes.services.recipe_components_normalize.apply_derived_percentages",
            side_effect=AssertionError("0031 mag de live functie niet gebruiken"),
        ):
            _0031.backfill_component_pct(global_apps, None)
