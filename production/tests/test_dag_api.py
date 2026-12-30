"""Tests for the dag-API endpoint (GET + POST)."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from django.contrib.auth.models import User
from django.test import Client, TestCase

from core.models import Tenant, TenantStaff
from customers.models import Customer
from orders.models import PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from production.models import StockProduction
from products.models import (
    DailyCapacityOverride,
    PeriodCapacityLimit,
    PriceCategory,
    Product,
    ProductCategory,
    ProductPrice,
    VatCategory,
)


class DagApiViewTests(TestCase):
    """Tests for dag_api_view GET and POST."""

    def setUp(self) -> None:
        self.client = Client()
        self.user = User.objects.create_user(username="baker", password="testpass123")

        self.tenant = Tenant.load()
        TenantStaff.objects.create(user=self.user, tenant=self.tenant, role=TenantStaff.ROLE_OWNER)
        self.client.login(username="baker", password="testpass123")
        self.tenant.production_lead_days = 0
        self.tenant.save()

        self.vat = VatCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="hoog",
            defaults={"name": "BTW Hoog", "rate": Decimal("0.2100")},
        )[0]
        self.price_cat = PriceCategory.objects.get_or_create(
            tenant=self.tenant,
            slug="retail",
            defaults={"name": "Retail", "display_incl_vat": True},
        )[0]
        self.category = ProductCategory.objects.create(
            tenant=self.tenant,
            name="Brood",
            slug="brood",
            display_order=1,
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Desembrood",
            sku="DSM001",
            is_active=True,
            vat_category=self.vat,
        )
        self.product.categories.add(self.category)
        ProductPrice.objects.get_or_create(
            product=self.product,
            category=self.price_cat,
            defaults={"price": Decimal("6.50")},
        )

        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Test", email="test@test.nl"
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
        )
        self.test_date = date(2026, 3, 15)
        self.url = f"/production/api/dag/{self.test_date.isoformat()}/"

    # -- GET tests --

    def test_get_with_orders(self) -> None:
        """GET returns correct JSON with order quantities."""
        create_order(
            customer=self.customer,
            lines=[OrderLineInput(product_id=self.product.id, quantity=5)],
            fulfilment_type="pickup",
            payment_method="cod",
            pickup_date=self.test_date,
            pickup_location=self.location,
            tenant=self.tenant,
        )
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        self.assertEqual(data["date"], "2026-03-15")
        self.assertIsInstance(data["categories"], list)
        self.assertGreaterEqual(len(data["categories"]), 1)

        brood_cat = next(c for c in data["categories"] if c["name"] == "Brood")
        self.assertEqual(brood_cat["categorie_id"], self.category.pk)
        desem = next(p for p in brood_cat["products"] if p["name"] == "Desembrood")
        self.assertEqual(desem["besteld"], 5)
        self.assertEqual(desem["extra"], 0)
        self.assertEqual(desem["totaal"], 5)

    def test_get_empty_date(self) -> None:
        """GET for a date without data returns empty categories, no error."""
        resp = self.client.get("/production/api/dag/2030-01-01/")
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["date"], "2030-01-01")
        # All categories have empty product lists (no orders/stock)
        for cat in data["categories"]:
            for product in cat["products"]:
                self.assertEqual(product["besteld"], 0)
                self.assertEqual(product["extra"], 0)
                self.assertEqual(product["totaal"], 0)

    def test_get_invalid_date_text(self) -> None:
        """GET with non-date string returns 400."""
        resp = self.client.get("/production/api/dag/gisteren/")
        self.assertEqual(resp.status_code, 400)

    def test_get_invalid_date_numbers(self) -> None:
        """GET with impossible date returns 400."""
        resp = self.client.get("/production/api/dag/2026-99-99/")
        self.assertEqual(resp.status_code, 400)

    # -- POST tests --

    def test_post_upsert_creates_record(self) -> None:
        """POST creates a new StockProduction record."""
        resp = self.client.post(
            self.url,
            data=json.dumps({"products": [{"product_id": self.product.id, "quantity": 8}]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        # Verify StockProduction was created
        self.assertTrue(
            StockProduction.objects.filter(
                tenant=self.tenant,
                product=self.product,
                production_date=self.test_date,
                quantity=8,
            ).exists()
        )

        # Response reflects updated data
        brood_cat = next(c for c in data["categories"] if c["name"] == "Brood")
        desem = next(p for p in brood_cat["products"] if p["name"] == "Desembrood")
        self.assertEqual(desem["extra"], 8)
        self.assertEqual(desem["totaal"], 8)

    def test_post_upsert_updates_existing(self) -> None:
        """POST updates an existing StockProduction record."""
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=self.test_date,
            quantity=5,
        )
        resp = self.client.post(
            self.url,
            data=json.dumps({"products": [{"product_id": self.product.id, "quantity": 12}]}),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)

        sp = StockProduction.objects.get(
            tenant=self.tenant,
            product=self.product,
            production_date=self.test_date,
        )
        self.assertEqual(sp.quantity, 12)

    # -- day_capacity + binding_layer (matrix-veld toont de echte dag-laag) --

    def _product_payload(self, data: dict[str, Any]) -> dict[str, Any]:
        brood_cat = next(c for c in data["categories"] if c["name"] == "Brood")
        return next(p for p in brood_cat["products"] if p["name"] == "Desembrood")

    def test_day_capacity_and_binding_follow_the_override(self) -> None:
        """Dag-instelling 15 bij weekplan 11: day_capacity 15, binding_layer 'day'.

        Voorrangsregel: op een dag met een handmatige instelling geldt de week
        niet, dus ook het oude capacity-veld komt op 15 uit (geen verspring meer).
        """
        self.product.weekly_capacity = 11
        self.product.save(update_fields=["weekly_capacity"])
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.test_date, capacity=15, tenant=self.tenant
        )
        resp = self.client.get(self.url)
        payload = self._product_payload(resp.json())
        self.assertEqual(payload["day_capacity"], 15)
        self.assertEqual(payload["binding_layer"], "day")
        self.assertEqual(payload["capacity"], 15)

    def test_day_capacity_none_with_only_weekcap(self) -> None:
        """Alleen een weekcap: geen dag-laag, binding_layer 'week'."""
        self.product.weekly_capacity = 20
        self.product.save(update_fields=["weekly_capacity"])
        resp = self.client.get(self.url)
        payload = self._product_payload(resp.json())
        self.assertIsNone(payload["day_capacity"])
        self.assertEqual(payload["binding_layer"], "week")

    def test_day_capacity_zero_override(self) -> None:
        """Nul is een aantal: override 0 komt door als 0, binding_layer 'day'."""
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.test_date, capacity=0, tenant=self.tenant
        )
        resp = self.client.get(self.url)
        payload = self._product_payload(resp.json())
        self.assertEqual(payload["day_capacity"], 0)
        self.assertEqual(payload["binding_layer"], "day")

    def test_no_caps_day_capacity_and_binding_none(self) -> None:
        """Geen enkele cap: day_capacity en binding_layer allebei None."""
        resp = self.client.get(self.url)
        payload = self._product_payload(resp.json())
        self.assertIsNone(payload["day_capacity"])
        self.assertIsNone(payload["binding_layer"])

    def test_save_roundtrip_keeps_typed_value(self) -> None:
        """POST dag-instelling 15 bij weekplan 11: response toont 15 en bindt op 'day'."""
        self.product.weekly_capacity = 11
        self.product.save(update_fields=["weekly_capacity"])
        resp = self.client.post(
            self.url,
            data=json.dumps(
                {
                    "products": [],
                    "capacity_overrides": [{"product_id": self.product.id, "capacity": 15}],
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        payload = self._product_payload(resp.json())
        self.assertEqual(payload["day_capacity"], 15)
        self.assertEqual(payload["binding_layer"], "day")

    def test_other_tenant_override_does_not_leak_into_day_capacity(self) -> None:
        """Een override van een andere tenant vult day_capacity niet."""
        other_tenant = Tenant.objects.create(name="Ander", slug="ander")
        other_product = Product.objects.create(
            tenant=other_tenant, name="Desembrood", sku="DSM001-B"
        )
        DailyCapacityOverride.objects.create(
            product=other_product, date=self.test_date, capacity=3, tenant=other_tenant
        )
        resp = self.client.get(self.url)
        payload = self._product_payload(resp.json())
        self.assertIsNone(payload["day_capacity"])
        self.assertIsNone(payload["binding_layer"])

    # -- over_plan: het matrix-icoontje "boven je weekplan" --

    def test_over_plan_on_when_override_exceeds_the_week(self) -> None:
        """Dag-instelling 30 bij weekplan 11: over_plan staat aan."""
        self.product.weekly_capacity = 11
        self.product.save(update_fields=["weekly_capacity"])
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.test_date, capacity=30, tenant=self.tenant
        )
        payload = self._product_payload(self.client.get(self.url).json())
        self.assertTrue(payload["over_plan"])

    def test_over_plan_off_when_override_fits_within_the_week(self) -> None:
        """Dag-instelling 8 bij weekplan 11: past binnen het plan, dus uit."""
        self.product.weekly_capacity = 11
        self.product.save(update_fields=["weekly_capacity"])
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.test_date, capacity=8, tenant=self.tenant
        )
        payload = self._product_payload(self.client.get(self.url).json())
        self.assertFalse(payload["over_plan"])

    def test_over_plan_off_without_override_even_if_week_is_stricter(self) -> None:
        """Geen dag-instelling: de planning geldt gewoon, dus niets te overschrijden."""
        self.product.daily_capacity = 20
        self.product.weekly_capacity = 11
        self.product.save(update_fields=["daily_capacity", "weekly_capacity"])
        payload = self._product_payload(self.client.get(self.url).json())
        self.assertFalse(payload["over_plan"])

    def test_over_plan_on_when_override_exceeds_a_covering_period(self) -> None:
        """Ook een periodelimiet telt: dag-instelling 30 boven periodeplan 8."""
        PeriodCapacityLimit.objects.create(
            product=self.product,
            start_date=self.test_date,
            end_date=self.test_date,
            capacity=8,
            tenant=self.tenant,
        )
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.test_date, capacity=30, tenant=self.tenant
        )
        payload = self._product_payload(self.client.get(self.url).json())
        self.assertTrue(payload["over_plan"])

    def test_over_plan_ignores_other_tenant_override(self) -> None:
        """Een override van een andere tenant zet het icoontje hier niet aan."""
        self.product.weekly_capacity = 11
        self.product.save(update_fields=["weekly_capacity"])
        other_tenant = Tenant.objects.create(name="Ander2", slug="ander2")
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.test_date, capacity=30, tenant=other_tenant
        )
        payload = self._product_payload(self.client.get(self.url).json())
        self.assertFalse(payload["over_plan"])

    def test_matrix_available_matches_the_engine_on_an_override_day(self) -> None:
        """Matrix-pad geeft hetzelfde getal als de motor (webshop/checkout).

        Dag-instelling 30 bij weekplan 11: de matrix toont day_capacity 30 en
        available 30, gelijk aan get_availability voor dezelfde input.
        """
        from products.services.availability import get_availability

        self.product.weekly_capacity = 11
        self.product.save(update_fields=["weekly_capacity"])
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.test_date, capacity=30, tenant=self.tenant
        )
        payload = self._product_payload(self.client.get(self.url).json())
        self.assertEqual(payload["day_capacity"], 30)
        self.assertEqual(
            payload["available"], get_availability(self.product, self.test_date, self.tenant)
        )
        self.assertEqual(payload["available"], 30)

    # -- Auth test --

    def test_requires_login(self) -> None:
        """Anonymous users are redirected to login."""
        self.client.logout()
        resp = self.client.get(self.url)
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])

    # -- Ruimte-kolom: boven de limiet + uitleg voor het ballonnetje --

    def _met_extra(self, aantal: int) -> dict[str, Any]:
        self.product.daily_capacity = 5
        self.product.save(update_fields=["daily_capacity"])
        StockProduction.objects.create(
            tenant=self.tenant,
            product=self.product,
            production_date=self.test_date,
            quantity=aantal,
        )
        return self._product_payload(self.client.get(self.url).json())

    def test_extra_boven_de_daglimiet_geeft_boven_limiet_en_uitleg(self) -> None:
        p = self._met_extra(7)
        self.assertEqual((p["available"], p["boven_limiet"]), (0, 2))
        self.assertEqual(
            p["ruimte_uitleg"],
            "Je bakt 7 en je daglimiet is 5: 2 boven je limiet. De webshop verkoopt niets meer.",
        )

    def test_schakelaar_uit_extra_telt_niet_voor_de_ruimte(self) -> None:
        self.tenant.extra_telt_in_limiet = False
        self.tenant.save(update_fields=["extra_telt_in_limiet"])
        p = self._met_extra(7)
        self.assertEqual((p["available"], p["boven_limiet"]), (5, 0))

    def test_zonder_limiet_geen_uitleg(self) -> None:
        p = self._product_payload(self.client.get(self.url).json())
        self.assertEqual((p["boven_limiet"], p["ruimte_uitleg"]), (0, None))
