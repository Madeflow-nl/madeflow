"""Tests for orders.services.sidebar_service.get_sidebar_counts."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

from django.core.cache import cache
from django.utils import timezone

from core.models import Tenant
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Invoice, Order, PickupLocation
from orders.services.pickup_reminder import count_for_tenant
from orders.services.sidebar_service import get_sidebar_counts
from payments.models import Payment


def cache_leegmaken() -> None:
    cache.clear()


class SidebarCountsTests(MadeFlowTestCase):
    """Tests for get_sidebar_counts()."""

    def setUp(self) -> None:
        super().setUp()
        self.location = PickupLocation.objects.create(name="Winkel", tenant=self.tenant)

    def _create_order(self, **kwargs: Any) -> Order:
        """Helper to create an order with sensible defaults."""
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "processing",
            "order_date": timezone.now(),
            "pickup_date": timezone.localdate(),
            "pickup_location": self.location,
            "total": Decimal("25.00"),
            "is_seen": True,
            "fulfilment_type": "pickup",
        }
        defaults.update(kwargs)
        return Order.objects.create(**defaults)

    # --- orders_open tests ---

    def test_empty_database_returns_zeros(self) -> None:
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["orders_open"], 0)
        self.assertEqual(counts["admin_tasks"], 0)

    def test_processing_orders_counted_in_orders_open(self) -> None:
        self._create_order(status="processing")
        self._create_order(status="processing")
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["orders_open"], 2)

    def test_ready_pickup_and_ready_shipping_counted_in_orders_open(self) -> None:
        self._create_order(status="ready_pickup")
        self._create_order(status="ready_shipping")
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["orders_open"], 2)

    def test_completed_orders_not_in_orders_open(self) -> None:
        self._create_order(status="completed")
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["orders_open"], 0)

    # --- admin_tasks = facturen die aandacht vragen ---

    def _factuur(self, nummer: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "tenant": self.tenant,
            "invoice_number": nummer,
            "invoice_date": date(2026, 11, 1),
            "due_date": date.today() - timedelta(days=5),
            "total_excl_vat": Decimal("25.00"),
            "total_vat": Decimal("0.00"),
            "total_incl_vat": Decimal("25.00"),
            "sent_at": timezone.now(),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def test_orders_en_betalingen_tellen_niet_mee_in_factuurteller(self) -> None:
        """Regressie factuurteller (15 dec 2026): de teller bij Facturen liep alleen op,
        omdat hij bestellingen op rekening telde (``invoice_status`` blijft "" na betaling),
        plus klaar-voor-verzending en mislukte betalingen. Het telt nu alleen facturen."""
        self._create_order(status="ready_shipping", fulfilment_type="delivery")
        failed = self._create_order(status="processing")
        Payment.objects.create(order=failed, amount=Decimal("25.00"), status="failed")
        self._create_order(
            status="completed", payment_method="on_account", invoice_status="", invoice=None
        )
        self.assertEqual(get_sidebar_counts(self.tenant)["admin_tasks"], 0)

    def test_verlopen_verstuurde_factuur_telt_mee(self) -> None:
        self._factuur("MF-T-1")
        self.assertEqual(get_sidebar_counts(self.tenant)["admin_tasks"], 1)

    def test_niet_verstuurde_factuur_telt_mee(self) -> None:
        self._factuur("MF-T-2", sent_at=None)
        self.assertEqual(get_sidebar_counts(self.tenant)["admin_tasks"], 1)

    def test_betaalde_open_en_credit_facturen_tellen_niet_mee(self) -> None:
        self._factuur("MF-T-3", is_paid=True)  # betaald
        self._factuur("MF-T-4", due_date=date.today() + timedelta(days=10))  # nog niet verlopen
        self._factuur("MF-T-5", is_credit_note=True, sent_at=None)  # creditfactuur
        self.assertEqual(get_sidebar_counts(self.tenant)["admin_tasks"], 0)

    # --- cod_overdue (voltooi-herinnering) ---

    def test_cod_overdue_counts_waiting_pickup(self) -> None:
        yesterday = timezone.localdate() - timedelta(days=1)
        self._create_order(status="ready_pickup", payment_method="cod", pickup_date=yesterday)
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["cod_overdue"], 1)
        # Zelfde gedeelde bron als de bestellijst-balk: geen drift.
        self.assertEqual(counts["cod_overdue"], count_for_tenant(self.tenant))

    def test_cod_overdue_telt_elke_betaalwijze_niet_afgerond(self) -> None:
        # De productowner, 20 dec 2026: elke klaar-bestelling na haar dag, niet alleen contant.
        yesterday = timezone.localdate() - timedelta(days=1)
        self._create_order(status="ready_pickup", payment_method="mollie", pickup_date=yesterday)
        self._create_order(
            status="ready_shipping",
            payment_method="on_account",
            pickup_date=None,
            delivery_date=yesterday,
            fulfilment_type="delivery",
        )
        self._create_order(status="completed", payment_method="cod", pickup_date=yesterday)
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["cod_overdue"], 2)

    # --- post_te_doen (tab Post) ---

    def test_post_te_doen_telt_post_die_nog_weg_moet(self) -> None:
        post = {"fulfilment_type": "delivery", "pickup_date": None, "shipping_method": "pakket"}
        self._create_order(status="processing", **post)
        self._create_order(status="processing", **post)
        self._create_order(status="ready_shipping", **post)  # al onderweg
        self._create_order(status="pending", **post)  # nog niet betaald
        self._create_order(status="processing", is_split_parent=True, **post)
        self._create_order(status="processing")  # afhalen
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["post_te_doen"], 2)

    # --- tenant isolation ---

    def test_tenant_isolation(self) -> None:
        """Orders from another tenant must not be counted."""
        other_tenant = Tenant.objects.create(
            name="Andere Bakkerij",
            slug="andere",
            domain="andere.example.com",
        )
        other_location = PickupLocation.objects.create(name="Andere Winkel", tenant=other_tenant)
        Order.objects.create(
            tenant=other_tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=other_location,
            total=Decimal("25.00"),
            is_seen=True,
        )
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["orders_open"], 0)
        self.assertEqual(counts["admin_tasks"], 0)

    # --- None tenant ---

    def test_none_tenant_returns_zeros(self) -> None:
        counts = get_sidebar_counts(None)
        self.assertEqual(counts["orders_open"], 0)
        self.assertEqual(counts["admin_tasks"], 0)

    # --- cache + distinct (COMMIT_3) ---

    def test_second_call_within_ttl_zero_queries(self) -> None:
        """Tweede aanroep binnen de TTL leest uit de cache: geen queries.

        MadeFlowTestCase.setUp leegt de cache, dus de eerste aanroep is koud
        (vult de cache); de tweede is warm. LocMem-cache (test-settings) raakt
        de DB niet, dus de warme aanroep doet 0 queries.
        """
        self._create_order(status="processing")
        get_sidebar_counts(self.tenant)  # koud: berekent + cachet
        with self.assertNumQueries(0):
            get_sidebar_counts(self.tenant)  # warm: geen query

    def test_multi_payment_order_not_double_counted(self) -> None:
        """Een order met meerdere betalingen telt door distinct=True maar 1x.

        Borgt dat de payments-join in het aggregaat de andere counts niet
        vermenigvuldigt (zou zonder distinct=True gebeuren).
        """
        order = self._create_order(status="processing")
        Payment.objects.create(order=order, amount=Decimal("25.00"), status="failed")
        Payment.objects.create(order=order, amount=Decimal("25.00"), status="expired")
        counts = get_sidebar_counts(self.tenant)
        self.assertEqual(counts["orders_open"], 1)  # niet 2 ondanks 2 betalingen


class SidebarCountsCacheIsolationTests(TwoTenantTestCase):
    """De per-tenant cache lekt niet tussen tenants (verschillende keys)."""

    def _open_order(self, tenant: Tenant, location: PickupLocation) -> Order:
        return Order.objects.create(
            tenant=tenant,
            customer=self.customer if tenant == self.tenant else self.other_customer,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=location,
            total=Decimal("25.00"),
            is_seen=True,
            fulfilment_type="pickup",
        )

    def test_cache_is_tenant_isolated(self) -> None:
        loc_a = PickupLocation.objects.create(name="Winkel A", tenant=self.tenant)
        loc_b = PickupLocation.objects.create(name="Winkel B", tenant=self.other_tenant)
        self._open_order(self.tenant, loc_a)
        self._open_order(self.tenant, loc_a)
        self._open_order(self.other_tenant, loc_b)

        # Beide tenants vullen hun eigen cache-key; waarden mogen niet mengen.
        self.assertEqual(get_sidebar_counts(self.tenant)["orders_open"], 2)
        self.assertEqual(get_sidebar_counts(self.other_tenant)["orders_open"], 1)
        # Tweede (warme) aanroep blijft per tenant correct - geen key-collision.
        self.assertEqual(get_sidebar_counts(self.tenant)["orders_open"], 2)
        self.assertEqual(get_sidebar_counts(self.other_tenant)["orders_open"], 1)
