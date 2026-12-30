"""Auto-gesplitst uit api/tests_product_api.py (3.2.4b, 2026-05-03)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.test import override_settings
from rest_framework.test import APIClient

from api.tests._base import ProductAPITestBase, _url
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from products.models import (
    DailyCapacityOverride,
    PeriodCapacityLimit,
    Product,
    ProductChangeLog,
    ProductPrice,
)


class ProductAvailabilitySaveTest(ProductAPITestBase):
    """Test saving availability fields via API."""

    def test_save_available_days(self) -> None:
        """PATCH with available_days saves correctly."""
        product = Product.objects.create(name="Test", sku="AV-001", tenant=self.tenant)
        resp = self.api.patch(
            _url(product.pk),
            {"available_days": [3, 6]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.available_days, [3, 6])

    def test_save_seasonal_fields(self) -> None:
        """PATCH with available_from and available_until saves correctly."""
        product = Product.objects.create(name="Seizoen", sku="AV-002", tenant=self.tenant)
        resp = self.api.patch(
            _url(product.pk),
            {"available_from": "2026-04-01", "available_until": "2026-04-30"},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(str(product.available_from), "2026-04-01")
        self.assertEqual(str(product.available_until), "2026-04-30")

    def test_save_invalid_available_days(self) -> None:
        """PATCH with invalid available_days returns 400."""
        product = Product.objects.create(name="Bad", sku="AV-003", tenant=self.tenant)
        resp = self.api.patch(
            _url(product.pk),
            {"available_days": [0, 8]},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_detail_includes_availability_fields(self) -> None:
        """GET detail includes available_from, available_until, available_days."""
        product = Product.objects.create(
            name="Detail",
            sku="AV-004",
            tenant=self.tenant,
            available_days=[3, 6],
        )
        data = self.api.get(_url(product.pk)).json()
        self.assertEqual(data["available_days"], [3, 6])
        self.assertIn("available_from", data)
        self.assertIn("available_until", data)

    def test_clear_availability_to_always(self) -> None:
        """PATCH clearing all availability fields returns to 'always' mode."""
        product = Product.objects.create(
            name="Clear", sku="AV-005", tenant=self.tenant, available_days=[3, 6]
        )
        resp = self.api.patch(
            _url(product.pk),
            {"available_from": None, "available_until": None, "available_days": []},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.available_days, [])
        self.assertIsNone(product.available_from)
        self.assertIsNone(product.available_until)


class PeriodLimitAndFlagsSaveTest(ProductAPITestBase):
    """Serializer-tests voor week-limiet, verberg-schakelaars en eenmalig bereik."""

    def _make_product(self, sku: str, **kwargs: object) -> Product:
        return Product.objects.create(
            name="Stol", sku=sku, tenant=self.tenant, vat_category=self.vat_laag, **kwargs
        )

    # ── weekly_capacity ────────────────────────────────────
    def test_weekly_capacity_coerces_string(self) -> None:
        product = self._make_product("WK-001")
        resp = self.api.patch(_url(product.pk), {"weekly_capacity": "14"}, format="json")
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertEqual(product.weekly_capacity, 14)

    def test_weekly_capacity_zero_rejected(self) -> None:
        product = self._make_product("WK-002")
        resp = self.api.patch(_url(product.pk), {"weekly_capacity": 0}, format="json")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("weekly_capacity", resp.json())

    # ── verberg-schakelaars ────────────────────────────────
    def test_hide_flags_save(self) -> None:
        product = self._make_product("HF-001")
        resp = self.api.patch(
            _url(product.pk),
            {"hide_outside_availability": True, "hide_when_sold_out": True},
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        product.refresh_from_db()
        self.assertTrue(product.hide_outside_availability)
        self.assertTrue(product.hide_when_sold_out)

    # ── cross-field low_stock_threshold <= min(dag, week) ──
    def test_low_stock_threshold_above_weekly_rejected(self) -> None:
        product = self._make_product("LS-001")
        resp = self.api.patch(
            _url(product.pk),
            {"weekly_capacity": 5, "low_stock_threshold": 8},
            format="json",
        )
        self.assertEqual(resp.status_code, 400)
        self.assertIn("low_stock_threshold", resp.json())

    # ── eenmalig bereik (nested) ───────────────────────────
    def test_period_limit_nested_create(self) -> None:
        product = self._make_product("PL-001")
        resp = self.api.patch(
            _url(product.pk),
            {
                "period_limits": [
                    {"start_date": "2026-04-03", "end_date": "2026-04-06", "capacity": 30}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        limits = PeriodCapacityLimit.objects.filter(product=product)
        self.assertEqual(limits.count(), 1)
        pl = limits.first()
        assert pl is not None
        self.assertEqual(pl.capacity, 30)
        self.assertEqual(pl.tenant, self.tenant)

    def test_period_limit_nested_update_and_delete(self) -> None:
        product = self._make_product("PL-002")
        keep = PeriodCapacityLimit.objects.create(
            product=product,
            tenant=self.tenant,
            start_date="2026-04-03",
            end_date="2026-04-06",
            capacity=30,
        )
        PeriodCapacityLimit.objects.create(
            product=product,
            tenant=self.tenant,
            start_date="2026-05-01",
            end_date="2026-05-07",
            capacity=10,
        )
        # Stuur alleen 'keep' mee (gewijzigd capacity); de andere moet verdwijnen.
        resp = self.api.patch(
            _url(product.pk),
            {
                "period_limits": [
                    {
                        "id": keep.pk,
                        "start_date": "2026-04-03",
                        "end_date": "2026-04-06",
                        "capacity": 45,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        limits = PeriodCapacityLimit.objects.filter(product=product)
        self.assertEqual(limits.count(), 1)
        keep.refresh_from_db()
        self.assertEqual(keep.capacity, 45)

    def test_period_limit_start_after_end_rejected(self) -> None:
        product = self._make_product("PL-003")
        resp = self.api.patch(
            _url(product.pk),
            {
                "period_limits": [
                    {"start_date": "2026-04-06", "end_date": "2026-04-03", "capacity": 30}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_period_limit_capacity_zero_accepted(self) -> None:
        """Nul is een aantal: 0 = 'deze periode niks verkopen', geen 400 meer."""
        product = self._make_product("PL-004")
        resp = self.api.patch(
            _url(product.pk),
            {
                "period_limits": [
                    {"start_date": "2026-04-03", "end_date": "2026-04-06", "capacity": 0}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        limit = PeriodCapacityLimit.objects.get(product=product, tenant=self.tenant)
        self.assertEqual(limit.capacity, 0)

    def test_period_limit_capacity_negative_rejected(self) -> None:
        product = self._make_product("PL-006")
        resp = self.api.patch(
            _url(product.pk),
            {
                "period_limits": [
                    {"start_date": "2026-04-03", "end_date": "2026-04-06", "capacity": -1}
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 400)

    def test_period_limit_cross_tenant_id_not_mutated(self) -> None:
        """Misbruik: een id van een ander tenant's bereik mag niet worden gewijzigd."""
        other_tenant = Tenant.objects.create(name="Andere", slug="andere-pl")
        other_product = Product.objects.create(name="X", sku="OT-1", tenant=other_tenant)
        foreign = PeriodCapacityLimit.objects.create(
            product=other_product,
            tenant=other_tenant,
            start_date="2026-04-03",
            end_date="2026-04-06",
            capacity=99,
        )
        product = self._make_product("PL-005")
        resp = self.api.patch(
            _url(product.pk),
            {
                "period_limits": [
                    {
                        "id": foreign.pk,
                        "start_date": "2026-04-03",
                        "end_date": "2026-04-06",
                        "capacity": 1,
                    }
                ]
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 200)
        # De vreemde rij is onaangeroerd...
        foreign.refresh_from_db()
        self.assertEqual(foreign.capacity, 99)
        self.assertEqual(foreign.product, other_product)
        # ...en er is een NIEUWE rij voor het eigen product aangemaakt.
        own = PeriodCapacityLimit.objects.filter(product=product)
        self.assertEqual(own.count(), 1)

    # ── detail + audit ─────────────────────────────────────
    def test_detail_includes_new_fields(self) -> None:
        product = self._make_product("DT-001", weekly_capacity=40)
        PeriodCapacityLimit.objects.create(
            product=product,
            tenant=self.tenant,
            start_date="2026-04-03",
            end_date="2026-04-06",
            capacity=30,
        )
        data = self.api.get(_url(product.pk)).json()
        self.assertEqual(data["weekly_capacity"], 40)
        self.assertIn("hide_outside_availability", data)
        self.assertIn("hide_when_sold_out", data)
        self.assertEqual(len(data["period_limits"]), 1)

    def test_audit_logs_weekly_capacity(self) -> None:
        product = self._make_product("AU-001")
        self.api.patch(_url(product.pk), {"weekly_capacity": 25}, format="json")
        log = ProductChangeLog.objects.filter(product=product, action="updated").first()
        assert log is not None
        self.assertIn("weekly_capacity", log.changes)


@override_settings(ROOT_URLCONF="api.urls")
class BackofficeIsAvailableRegressionTest(MadeFlowTestCase):
    """Products with is_available=False must STILL appear in backoffice views."""

    def setUp(self) -> None:
        super().setUp()

        self.unavailable_product = Product.objects.create(
            tenant=self.tenant,
            name="Geheime Taart",
            sku="UNAVAIL-002",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.unavailable_product,
            category=self.price_category,
            price=Decimal("12.00"),
            is_available=False,
        )

    def test_backoffice_api_shows_unavailable_product(self) -> None:
        """Backoffice product management API must still list unavailable products."""
        api = APIClient()
        api.force_authenticate(user=self.user)
        response = api.get("/products/manage/")
        self.assertEqual(response.status_code, 200)
        data = response.json()
        results = data["results"] if isinstance(data, dict) and "results" in data else data
        product_ids = [p["id"] for p in results]
        self.assertIn(self.unavailable_product.id, product_ids)

    def test_get_retail_price_returns_price_for_unavailable(self) -> None:
        """Product.get_retail_price() must return price regardless of is_available."""
        price = self.unavailable_product.get_retail_price()
        self.assertEqual(price, Decimal("12.00"))


class CapacityOverridesInListPayloadTests(FrozenTimeMixin, ProductAPITestBase):
    """capacity_overrides (dag-API-caps) als read-only lijst in de rij-payload.

    FrozenTimeMixin: het filter "date >= vandaag" leest de klok; vast op
    wo 2026-05-06 zodat gisteren/vandaag/toekomst deterministisch zijn.
    """

    TODAY = date(2026, 5, 6)

    def setUp(self) -> None:
        super().setUp()
        self.product = Product.objects.create(
            name="Brood", sku="CO-001", tenant=self.tenant, is_active=True
        )

    def _row_for(self, pk: int) -> dict[str, object]:
        data = self.api.get(_url()).json()
        results = data["results"] if isinstance(data, dict) and "results" in data else data
        for row in results:
            if row["id"] == pk:
                found: dict[str, object] = row
                return found
        raise AssertionError(f"product {pk} niet in lijst-payload")

    def test_only_today_and_future_sorted(self) -> None:
        """Gisteren valt eraf; vandaag en later komen door, gesorteerd op datum."""
        for day, cap in [
            (self.TODAY - timedelta(days=1), 4),
            (self.TODAY + timedelta(days=7), 9),
            (self.TODAY, 5),
        ]:
            DailyCapacityOverride.objects.create(
                product=self.product, date=day, capacity=cap, tenant=self.tenant
            )
        row = self._row_for(self.product.pk)
        self.assertEqual(
            row["capacity_overrides"],
            [
                {"date": "2026-05-06", "capacity": 5},
                {"date": "2026-05-13", "capacity": 9},
            ],
        )

    def test_zero_capacity_passes_through(self) -> None:
        """Nul is een aantal: override 0 komt door als 0, wordt niet weggefilterd."""
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.TODAY, capacity=0, tenant=self.tenant
        )
        row = self._row_for(self.product.pk)
        self.assertEqual(row["capacity_overrides"], [{"date": "2026-05-06", "capacity": 0}])

    def test_no_overrides_empty_list(self) -> None:
        row = self._row_for(self.product.pk)
        self.assertEqual(row["capacity_overrides"], [])

    def test_other_tenant_override_not_leaked(self) -> None:
        """Een override-rij met een ander tenant-id mag nooit in de payload komen."""
        other_tenant = Tenant.objects.create(name="Andere", slug="andere-co")
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.TODAY, capacity=3, tenant=other_tenant
        )
        row = self._row_for(self.product.pk)
        self.assertEqual(row["capacity_overrides"], [])

    def test_list_query_budget_one_extra(self) -> None:
        """Query-budget: de overrides kosten precies 1 vaste query voor de hele lijst."""
        DailyCapacityOverride.objects.create(
            product=self.product, date=self.TODAY, capacity=5, tenant=self.tenant
        )
        Product.objects.create(name="Krentenbol", sku="CO-002", tenant=self.tenant, is_active=True)
        with self.assertNumQueries(13):  # baseline was 12; overrides-prefetch = +1
            self.api.get(_url())
