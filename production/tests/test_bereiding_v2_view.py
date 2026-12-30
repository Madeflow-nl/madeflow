"""Integration tests voor de bereidingsoverzicht_pdf view (v2 renderer)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from io import BytesIO

from pypdf import PdfReader

from core.test_base import MadeFlowTestCase
from production.models import StockProduction
from products.models import Product, VatCategory
from recipes.constants import ComponentRole
from recipes.models import Ingredient, Recipe, RecipeComposition, RecipeIngredient


class BereidingV2ViewTests(MadeFlowTestCase):
    """GET /production/bereidingsoverzicht/pdf/ retourneert merged dagkaart+proceskaart."""

    def setUp(self) -> None:
        super().setUp()
        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.tarwebloem = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.water = Ingredient.objects.get(tenant=self.tenant, name="Water / H2O")
        self.zout = Ingredient.objects.get(tenant=self.tenant, name="Zout")
        self.day = date(2026, 3, 18)

    def _recipe(self, name: str) -> Recipe:
        recipe = Recipe.objects.create(
            tenant=self.tenant,
            name=name,
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.water,
            percentage=Decimal("65"),
            input_mode="pct",
            is_flour=False,
            display_order=1,
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.zout,
            percentage=Decimal("2"),
            input_mode="pct",
            is_flour=False,
            display_order=2,
        )
        return recipe

    def _product_with_stock(self, name: str, quantity: int = 6) -> Product:
        recipe = self._recipe(name)
        product = Product.objects.create(
            name=name,
            sku=f"V2V-{name}",
            is_active=True,
            vat_category=self.vat,
            recipe=recipe,
            weight_grams=500,
            tenant=self.tenant,
        )
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product,
            production_date=self.day,
            quantity=quantity,
        )
        return product

    def _url(self) -> str:
        return (
            "/production/bereidingsoverzicht/pdf/?period=custom"
            f"&start_date={self.day.isoformat()}"
            f"&end_date={self.day.isoformat()}"
        )

    def test_view_returns_200_and_pdf_content_type(self) -> None:
        self._product_with_stock("V2V-Simpel")
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("bereidingsoverzicht", resp["Content-Disposition"])

    def test_view_returns_at_least_one_page(self) -> None:
        basis = self._recipe("V2V-Basis")
        wrapper = Recipe.objects.create(
            tenant=self.tenant,
            name="V2V-Wrap",
            final_weight=Decimal("500"),
            is_active=True,
        )
        RecipeIngredient.objects.create(
            recipe=wrapper,
            ingredient=self.tarwebloem,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
            display_order=0,
        )
        RecipeComposition.objects.create(
            parent_recipe=wrapper,
            child_recipe=basis,
            role=ComponentRole.BASISDEEG,
            percentage=Decimal("80"),
            display_order=0,
        )
        product = Product.objects.create(
            name="V2V-Wrap",
            sku="V2V-Wrap",
            is_active=True,
            vat_category=self.vat,
            recipe=wrapper,
            weight_grams=500,
            tenant=self.tenant,
        )
        StockProduction.objects.create(
            tenant=self.tenant,
            product=product,
            production_date=self.day,
            quantity=6,
        )

        resp = self.client.get(self._url())
        reader = PdfReader(BytesIO(resp.content))
        self.assertGreaterEqual(
            len(reader.pages),
            1,
            "Bereidingsoverzicht moet minstens één werkvel opleveren",
        )

    def test_view_contains_the_werkvel_marker(self) -> None:
        self._product_with_stock("V2V-Marker")
        resp = self.client.get(self._url())
        reader = PdfReader(BytesIO(resp.content))
        text = "\n".join(p.extract_text() for p in reader.pages)
        # Normalize whitespace om de letter-spacing in de kop ("W E R K V E L") te matchen.
        normalized = "".join(text.split()).upper()
        self.assertIn("WERKVEL", normalized)
        self.assertNotIn("DAGKAART", normalized)
        self.assertNotIn("PROCESKAART", normalized)

    def test_view_handles_period_today(self) -> None:
        self._product_with_stock("V2V-Today")
        resp = self.client.get("/production/bereidingsoverzicht/pdf/?period=today")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")

    def test_view_returns_pdf_when_empty(self) -> None:
        """View moet ook een geldige PDF teruggeven als er geen orders/stock zijn."""
        resp = self.client.get(self._url())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"], "application/pdf")
        self.assertIn("bereidingsoverzicht", resp["Content-Disposition"])

    def test_view_requires_login(self) -> None:
        """Anonymous users worden naar login geredirect."""
        self.client.logout()
        resp = self.client.get("/production/bereidingsoverzicht/pdf/?period=today")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    def test_calculate_called_once_per_product(self) -> None:
        """Regressie: calc-engine mag per product ÉÉN keer draaien, niet twee.

        Voor COMMIT_2 werd `calculate()` 2× per product aangeroepen omdat
        `enrich_context_with_recipes` en `build_preparation_context` beide
        zelfstandig calc-en. Sinds de one-pass refactor deelt de orchestrator
        het resultaat via `compute_product_calc_results`.
        """
        from unittest.mock import patch

        # Twee products met recept, elk 1 stock-order op self.day.
        self._product_with_stock("V2V-Once-A")
        self._product_with_stock("V2V-Once-B")

        with patch(
            "production.services.preparation.calculate",
            wraps=__import__("recipes.services.recipe_calc", fromlist=["calculate"]).calculate,
        ) as spy:
            resp = self.client.get(self._url())
            self.assertEqual(resp.status_code, 200)

        # Precies 1 call per product. Meer betekent dubbel werk = regressie.
        self.assertEqual(
            spy.call_count,
            2,
            f"calculate() moet 1× per product draaien, kreeg {spy.call_count} calls",
        )
