"""Tests voor ``resolve_recipe_loss`` (verlies-cascade single source).

C2 (verlies-cascade): de gedeelde helper bepaalt het effectieve productie- en
bakverlies per recept via de cascade recept-override -> tenant-default -> 0.
Voorheen viel een recept zonder eigen instelling in bereiding/trace/massabalans
stil op 0% terug i.p.v. de bakkerij-standaard.
"""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase

from core.models import Tenant
from recipes.models import Recipe
from recipes.services.recipe_calc import resolve_recipe_loss


class ResolveRecipeLossTests(TestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.load()
        self.tenant.default_production_loss = Decimal("5.0")
        self.tenant.default_bake_loss = Decimal("10.0")
        self.tenant.save(update_fields=["default_production_loss", "default_bake_loss"])

    def test_zonder_override_volgt_tenant_default(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Geen-override",
            final_weight=Decimal("500"),
            production_loss=None,
            bake_loss=None,
        )

        prod, bake = resolve_recipe_loss(recept)

        self.assertEqual(prod, Decimal("5.0"))
        self.assertEqual(bake, Decimal("10.0"))

    def test_override_wint_van_tenant_default(self) -> None:
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Volledig-override",
            final_weight=Decimal("500"),
            production_loss=Decimal("18.0"),
            bake_loss=Decimal("3.0"),
        )

        prod, bake = resolve_recipe_loss(recept)

        self.assertEqual(prod, Decimal("18.0"))
        self.assertEqual(bake, Decimal("3.0"))

    def test_per_veld_cascade_alleen_productie_override(self) -> None:
        # Alleen het productieverlies is overschreven; bak volgt de tenant-default.
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Deels-override",
            final_weight=Decimal("500"),
            production_loss=Decimal("12.0"),
            bake_loss=None,
        )

        prod, bake = resolve_recipe_loss(recept)

        self.assertEqual(prod, Decimal("12.0"))
        self.assertEqual(bake, Decimal("10.0"))

    def test_expliciete_nul_override_blijft_nul(self) -> None:
        # Een bewust ingestelde 0% is een echte keuze, geen "leeg" -> blijft 0.
        recept = Recipe.objects.create(
            tenant=self.tenant,
            name="Nul-override",
            final_weight=Decimal("500"),
            production_loss=Decimal("0"),
            bake_loss=Decimal("0"),
        )

        prod, bake = resolve_recipe_loss(recept)

        self.assertEqual(prod, Decimal("0"))
        self.assertEqual(bake, Decimal("0"))

    def test_recept_zonder_tenant_valt_failsafe_op_nul(self) -> None:
        # Edge: een (niet-opgeslagen) recept zonder tenant mag niet crashen.
        recept = Recipe(name="Wees", final_weight=Decimal("500"))

        prod, bake = resolve_recipe_loss(recept)

        self.assertEqual(prod, Decimal("0"))
        self.assertEqual(bake, Decimal("0"))
