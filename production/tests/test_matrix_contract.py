"""Gedrag en volledige viewquerybasis vóór opsplitsing van de productiematrix."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order, OrderLine
from production.forms_matrix import MatrixPeriodForm
from production.models import StockProduction
from production.services import bulk_dag_projectie, bulk_nu_stand
from products.models import Product, ProductCategory
from recipes.models import Ingredient, Recipe, RecipeIngredient


class MatrixContractTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.day = timezone.localdate()
        self.next_day = self.day + timedelta(days=1)
        self.category = ProductCategory.objects.create(
            tenant=self.tenant, name="Brood", slug="brood"
        )
        self.ingredient = Ingredient.objects.get(tenant=self.tenant, name="Tarwebloem")
        self.product = self._product(1)
        self._line(self.product, self.day, 2, "Eerste tekst")
        self._line(self.product, self.next_day, 5, "Tweede tekst")
        for day, qty in ((self.day, 3), (self.next_day, 7)):
            StockProduction.objects.create(
                tenant=self.tenant, product=self.product, production_date=day, quantity=qty
            )
        self.foreign = Product.objects.create(
            tenant=self.other_tenant, name="Geheim", sku="FOREIGN", vat_category=self.other_vat_laag
        )
        self._line(self.foreign, self.day, 99, "Geheim")

    def _product(self, index: int) -> Product:
        recipe = Recipe.objects.create(
            tenant=self.tenant, name=f"Recept {index}", final_weight=Decimal("500")
        )
        RecipeIngredient.objects.create(
            recipe=recipe,
            ingredient=self.ingredient,
            percentage=Decimal("100"),
            input_mode="pct",
            is_flour=True,
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name=f"Brood {index:02}",
            sku=f"MATRIX-{index}",
            vat_category=self.vat_laag,
            recipe=recipe,
            weight_grams=500,
            houd_voorraad=True,
        )
        product.categories.add(self.category)
        return product

    def _line(
        self, product: Product | None, day: date, qty: int, text: str = "", **values: Any
    ) -> OrderLine:
        foreign = product is not None and product.tenant_id == self.other_tenant.pk
        order = Order.objects.create(
            tenant=self.other_tenant if foreign else self.tenant,
            customer=self.other_customer if foreign else self.customer,
            order_date=timezone.now(),
            production_date=day,
            pickup_date=day,
            status=values.pop("status", "processing"),
            total=Decimal(qty),
            **values,
        )
        return OrderLine.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=Decimal("1.00"),
            total_price=Decimal(qty),
            custom_text=text,
        )

    def _get(self, **overrides: Any) -> Any:
        params: dict[str, Any] = {
            "period": "custom",
            "start_date": self.day.isoformat(),
            "end_date": self.next_day.isoformat(),
        }
        params.update(overrides)
        response = self.client.get(
            "/production/", params, HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}"
        )
        self.assertEqual(response.status_code, 200)
        return response

    def test_versiewissel_staat_bovenaan_de_matrix(self) -> None:
        """Receptversies (ADR-0023): de melding uit de bereiding komt op het scherm."""
        from unittest import mock

        with mock.patch(
            "production.views.versiewissel_zinnen", return_value=["Dagbrood: nieuwe receptversie"]
        ):
            response = self._get()
        self.assertContains(response, "pm-versiewissels")
        self.assertContains(response, "Dagbrood: nieuwe receptversie")
        self.assertNotContains(self._get(), "pm-versiewissels")

    def test_custom_dates_keep_iso_acceptance_without_whitespace_normalization(self) -> None:
        for start in ("20260506", "2026-W19-3"):
            with self.subTest(start=start):
                ctx = self._get(start_date=start, end_date="20260507").context
                self.assertEqual(
                    (ctx["period"], ctx["date_from"], ctx["date_to"]),
                    ("custom", self.day, self.next_day),
                )
        for params in ({"start_date": " 2026-05-06 "}, {"start_date": ""}, {"end_date": ""}):
            with self.subTest(params=params):
                ctx = self._get(**params, dag=self.day.isoformat()).context
                self.assertEqual(
                    (ctx["period"], ctx["date_from"], ctx["date_to"]), ("today", self.day, self.day)
                )
                self.assertEqual(ctx["matrix_data"]["selectedDay"], self.day.isoformat())
        response = self.client.get(
            "/production/",
            {"period": "custom", "start_date": self.day.isoformat()},
            HTTP_HOST=f"backoffice.{self.TENANT_DOMAIN}",
        )
        self.assertEqual(response.context["period"], "today")

    def test_legacy_geeft_de_gewone_matrix(self) -> None:
        """R9e: de oude matrix is weg; ?legacy=1 (of iets anders) geeft de gewone, geen 500."""
        for value in ("", "0", "true", "1"):
            with self.subTest(value=value):
                response = self._get(legacy=value)
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "production/matrix_v2.html")
                for key in ("matrix_data", "days_columns", "recipe_urls_data", "recipe_names_data"):
                    self.assertIn(key, response.context)

    def test_day_columns_and_json_keep_order_stock_and_recipe_alignment(self) -> None:
        ctx = self._get(dag=self.next_day.isoformat()).context
        data = ctx["matrix_data"]
        self.assertEqual(data["days"], [self.day.isoformat(), self.next_day.isoformat()])
        self.assertEqual(data["orderData"], {self.product.pk: [2, 5]})
        self.assertEqual(data["stockData"], {self.product.pk: [3, 7]})
        self.assertEqual(data["catProducts"], {"Brood": [self.product.pk]})
        self.assertEqual(data["selectedDay"], self.next_day.isoformat())
        self.assertEqual(
            ctx["recipe_urls_data"],
            {self.product.pk: reverse("recipes:recipe_detail", args=[self.product.recipe_id])},
        )
        self.assertEqual(ctx["recipe_names_data"], {self.product.pk: "Recept 1"})
        category = ctx["production_ctx"].categories[0]
        product = category.products[0]
        for index, day in enumerate((self.day, self.next_day)):
            column = ctx["days_columns"][index]
            self.assertEqual(column["date"], day)
            self.assertIs(column["day_total"], ctx["production_ctx"].day_totals[day])
            self.assertIs(column["categories"][0]["products"][0]["dq"], product.per_day[day])
            self.assertIs(product.per_day_list[index], product.per_day[day])
        self.assertTrue(ctx["ingredient_totals_display"])
        self.assertIsInstance(ctx["ingredient_totals_display"][0][1][0][1], float)
        self.assertEqual(ctx["all_active_products"], [])

    def test_custom_text_is_tenant_scoped_and_keeps_its_own_status_selection(self) -> None:
        self._line(self.product, self.day, 1, "Afgerond", status="completed")
        self._line(self.product, self.day, 1, "Ouder", is_split_parent=True)
        free = self._line(None, self.day, 1, "Vrije tekst")
        ctx = self._get().context
        rows = [line for group in ctx["custom_text_lines_by_day"] for line in group["lines"]]
        self.assertEqual(
            {row["custom_text"] for row in rows}, {"Eerste tekst", "Tweede tekst", "Vrije tekst"}
        )
        self.assertEqual(
            next(row["product_name"] for row in rows if row["order_id"] == free.order_id), ""
        )
        self.assertEqual(ctx["matrix_data"]["orderData"], {self.product.pk: [3, 5]})

    def test_stock_switch_calls_each_bulk_reader_once_and_keeps_missing_cells(self) -> None:
        untracked = Product.objects.create(
            tenant=self.tenant, name="Zonder voorraad", sku="NO-STOCK", vat_category=self.vat_laag
        )
        untracked.categories.add(self.category)
        with (
            patch("production.views.bulk_nu_stand", wraps=bulk_nu_stand) as now,
            patch("production.views.bulk_dag_projectie", wraps=bulk_dag_projectie) as projected,
        ):
            self.assertFalse(self._get().context["voorraad_actief"])
            now.assert_not_called()
            projected.assert_not_called()
            self.tenant.voorraad_actief = True
            self.tenant.save(update_fields=["voorraad_actief"])
            response = self._get()
            now.assert_called_once()
            projected.assert_called_once()
        self.assertTrue(response.context["voorraad_actief"])
        product = response.context["production_ctx"].categories[0].products[0]
        self.assertEqual(len(product.projectie_cells), 2)
        self.assertEqual(product.voorraad_stand, 1)
        without_stock = next(
            p
            for p in response.context["production_ctx"].categories[0].products
            if p.product_id == untracked.pk
        )
        self.assertIsNone(without_stock.voorraad_stand)
        self.assertEqual(without_stock.projectie_cells, [None, None])

    def test_full_view_query_baseline_with_recipes_and_stock(self) -> None:
        # Volledige view inclusief drie vaste sessiecontroles sinds 59ee08f02.
        # Receptberekening kost bestaand twee queries per extra receptproduct.
        # +1 vast sinds VP-3b: de actieve eigen verkooppunten voor de dagpaneel-kolom.
        budgets = {
            (1, False): 27,
            (1, True): 38,
            (8, False): 41,
            (8, True): 52,
        }
        for size in (1, 8):
            if size == 8:
                for index in range(2, 9):
                    product = self._product(index)
                    self._line(product, self.day, index)
                    StockProduction.objects.create(
                        tenant=self.tenant,
                        product=product,
                        production_date=self.next_day,
                        quantity=index,
                    )
            for stock in (False, True):
                self.tenant.voorraad_actief = stock
                self.tenant.save(update_fields=["voorraad_actief"])
                self._get()  # Alleen requestcaches opwarmen, geen dataset weglaten.
                with self.assertNumQueries(budgets[(size, stock)]):
                    response = self._get()
                self.assertEqual(
                    len(response.context["production_ctx"].categories[0].products), size
                )


class MatrixPeriodFormTests(MadeFlowTestCase):
    def test_reversed_custom_range_keeps_selected_day(self) -> None:
        form = MatrixPeriodForm(
            {
                "period": "custom",
                "start_date": "20260507",
                "end_date": "2026-W19-3",
                "dag": "2026-05-07",
            },
            today=date(2026, 5, 6),
        )
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["date_from"], date(2026, 5, 6))
        self.assertEqual(form.cleaned_data["date_to"], date(2026, 5, 7))
        self.assertEqual(form.cleaned_data["selected_day"], "2026-05-07")

    def test_bad_custom_field_preserves_valid_day_after_fallback(self) -> None:
        form = MatrixPeriodForm(
            {
                "period": "custom",
                "start_date": " 2026-05-06 ",
                "end_date": "2026-05-07",
                "dag": "2026-05-06",
            },
            today=date(2026, 5, 6),
        )
        self.assertFalse(form.is_valid())
        self.assertEqual(form.cleaned_data["period"], "today")
        self.assertEqual(form.cleaned_data["selected_day"], "2026-05-06")

    def test_invalid_day_does_not_change_the_period(self) -> None:
        form = MatrixPeriodForm({"period": "tomorrow", "dag": "onbekend"}, today=date(2026, 5, 6))
        self.assertFalse(form.is_valid())
        self.assertEqual(form.cleaned_data["date_from"], date(2026, 5, 7))
        self.assertEqual(form.cleaned_data["date_to"], date(2026, 5, 7))
        self.assertIsNone(form.cleaned_data["selected_day"])

    def test_unknown_period_defaults_to_week_and_outside_day_is_unselected(self) -> None:
        form = MatrixPeriodForm({"period": " today ", "dag": "2026-05-11"}, today=date(2026, 5, 6))
        self.assertFalse(form.is_valid())
        self.assertEqual(form.cleaned_data["period"], "week")
        self.assertEqual(form.cleaned_data["date_from"], date(2026, 5, 4))
        self.assertEqual(form.cleaned_data["date_to"], date(2026, 5, 10))
        self.assertIsNone(form.cleaned_data["selected_day"])
