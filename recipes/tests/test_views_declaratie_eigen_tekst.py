"""Een nieuw allergeen en de eigen declaratietekst van de bakker, via de API (koude blik 69e148947,
M1).

"Ooit gesynchroniseerd" (``recipe_synced_at``) werd gelezen als "de declaratie volgt het recept";
dat stempel staat ook na synchroniseren met de ingrediëntentekst uit, en na een latere eigen tekst.
Een nieuw allergeen schreef dan de eigen tekst van de bakker weg op webshop en etiket.
"""

from __future__ import annotations

import json
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.test_base import TwoTenantTestCase
from products.models import Product
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient
from recipes.services.sync_products import _build_ingredients_text

EIGEN = "*biologische* tarwebloem (NL), zeezout. Bevat: gluten."


class EigenDeclaratieApiTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.client.force_login(self.user)
        self.desem = Recipe.objects.create(tenant=self.tenant, name="KB-desem")
        self.brood = Recipe.objects.create(tenant=self.tenant, name="KB-brood")
        self.bloem = Ingredient.objects.create(tenant=self.tenant, name="KB-tarwebloem")
        self.sesam = Ingredient.objects.create(tenant=self.tenant, name="KB-sesam")
        RecipeIngredient.objects.create(
            recipe=self.desem, ingredient=self.bloem, percentage=Decimal("90")
        )
        RecipeIngredient.objects.create(
            recipe=self.desem, ingredient=self.sesam, percentage=Decimal("10")
        )
        RecipeComposition.objects.create(
            parent_recipe=self.brood, child_recipe=self.desem, amount_grams=Decimal("500")
        )
        nu = timezone.now()
        self.eigen = Product.objects.create(
            tenant=self.tenant,
            name="KB-brood eigen tekst",
            recipe=self.brood,
            recipe_synced_at=nu,
            ingredients_text=EIGEN,
        )
        # Geschreven door MadeFlow (zoals "Sync nu"): onthouden in recipe_ingredients_text.
        geschreven = _build_ingredients_text(self.brood)
        self.volgt = Product.objects.create(
            tenant=self.tenant,
            name="KB-brood volgt",
            recipe=self.brood,
            recipe_synced_at=nu,
            ingredients_text=geschreven,
            recipe_ingredients_text=geschreven,
        )

    def test_nieuw_allergeen_laat_de_eigen_tekst_staan(self) -> None:
        r = self.client.post(
            reverse("recipes:api_ingredient_update", args=[self.sesam.pk]),
            json.dumps({"allergens": ["sesame"]}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        self.eigen.refresh_from_db()
        self.volgt.refresh_from_db()
        # Eigen tekst blijft; het allergeen komt wel op het product.
        self.assertEqual(self.eigen.ingredients_text, EIGEN)
        self.assertEqual(self.eigen.allergens, ["sesame"])
        # Een tekst die het recept volgt, krijgt het allergeen in de declaratie (rood 6).
        self.assertIn("KB-SESAM", self.volgt.ingredients_text)
        self.assertEqual(self.volgt.allergens, ["sesame"])


class DeclaratieUitHetProductformulierTests(EigenDeclaratieApiTests):
    """Koude blik 4d75c0e1a, H1: de synchroniseerknop in het productformulier vult de tekst uit het
    recept; die volgt het recept daarna, ook na een ingrediëntwissel. Een eigen tekst niet."""

    def _patch(self, product: Product, tekst: str) -> None:
        from rest_framework.test import APIClient

        api = APIClient()
        api.force_authenticate(user=self.user)
        r = api.patch(
            f"/api/products/manage/{product.pk}/",
            {"ingredients_text": tekst, "recipe_synced_at": timezone.now().isoformat()},
            format="json",
        )
        self.assertEqual(r.status_code, 200, r.content)

    def test_knop_tekst_volgt_een_wissel_eigen_tekst_niet(self) -> None:
        knop = Product.objects.create(tenant=self.tenant, name="KB-knop", recipe=self.brood)
        self._patch(knop, _build_ingredients_text(self.brood))
        self._patch(self.eigen, "Mijn eigen woorden: KB-TARWEBLOEM, KB-SESAM")
        knop.refresh_from_db()
        self.assertEqual(knop.recipe_ingredients_text, knop.ingredients_text)

        melk = Ingredient.objects.create(tenant=self.tenant, name="KB-melk")
        # Zelfde wissel als in de koude blik: het oude onderdeel verdwijnt uit het recept.
        RecipeIngredient.objects.filter(recipe=self.desem, ingredient=self.sesam).update(
            ingredient=melk
        )
        r = self.client.post(
            reverse("recipes:api_ingredient_update", args=[melk.pk]),
            json.dumps({"allergens": ["milk"]}),
            content_type="application/json",
        )
        self.assertEqual(r.status_code, 200, r.content)
        knop.refresh_from_db()
        self.eigen.refresh_from_db()
        self.assertIn("KB-MELK", knop.ingredients_text)
        self.assertNotIn("SESAM", knop.ingredients_text)
        self.assertIn("milk", knop.allergens)
        self.assertEqual(self.eigen.ingredients_text, "Mijn eigen woorden: KB-TARWEBLOEM, KB-SESAM")
        self.assertIn("milk", self.eigen.allergens)


class DeclaratieVullenMigratieTests(EigenDeclaratieApiTests):
    """products 0098: alleen een tekst die nu gelijk is aan het recept, telt als geschreven door
    MadeFlow; een eigen tekst blijft leeg (oude regel)."""

    def test_vul(self) -> None:
        import importlib

        from django.apps import apps

        Product.objects.update(recipe_ingredients_text=None)
        importlib.import_module("products.migrations.0098_product_recept_declaratie").vul(
            apps, None
        )
        self.volgt.refresh_from_db()
        self.eigen.refresh_from_db()
        self.assertEqual(self.volgt.recipe_ingredients_text, self.volgt.ingredients_text)
        self.assertIsNone(self.eigen.recipe_ingredients_text)

    def test_vul_zonder_live_code_breekt_migrate_niet(self) -> None:
        """Koude blik f87a5ff34 L3: verdwijnt of hernoemt de live helper later, dan laat de vulling
        alles leeg (de oude stand) en breekt ``migrate`` niet; zonder producten raakt hij de
        live code helemaal niet."""
        import importlib
        import sys
        from unittest.mock import patch

        from django.apps import apps

        vul = importlib.import_module("products.migrations.0098_product_recept_declaratie").vul
        Product.objects.update(recipe_ingredients_text=None)
        with patch.dict(sys.modules, {"recipes.services.sync_products": None}):
            vul(apps, None)
        self.volgt.refresh_from_db()
        self.assertIsNone(self.volgt.recipe_ingredients_text)

        Product.objects.all().delete()
        with patch.dict(
            sys.modules, {"recipes.services.sync_products": None, "recipes.models": None}
        ):
            vul(apps, None)

    def test_vul_fout_per_recept_in_een_savepoint(self) -> None:
        """Koude blik M2: een fout bij één recept mag de migratietransactie niet breken (op
        Postgres blokkeert een gevangen databasefout anders elke volgende query). Wat de helper
        vóór de fout deed, wordt teruggedraaid: dat bewijst het savepoint, ook op sqlite."""
        import importlib
        from unittest.mock import patch

        from django.apps import apps

        vul = importlib.import_module("products.migrations.0098_product_recept_declaratie").vul
        Product.objects.update(recipe_ingredients_text=None)

        def kapot(recept: Recipe) -> str:
            Recipe.objects.filter(pk=recept.pk).update(name="half geschreven")
            raise RuntimeError("helper faalt")

        with patch("recipes.services.sync_products._build_ingredients_text", kapot):
            vul(apps, None)
        self.brood.refresh_from_db()
        self.assertEqual(self.brood.name, "KB-brood")
        self.volgt.refresh_from_db()
        self.assertIsNone(self.volgt.recipe_ingredients_text)
