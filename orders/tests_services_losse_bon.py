"""Tests voor ``orders.services.losse_bon``: klant, prijs en notitie van de server.

Zie ``docs/features/kassa-upsell-gefactureerd.md``; de verkooppaden zelf staan in
``kassa/tests_losse_bon*.py``.
"""

from __future__ import annotations

from decimal import Decimal

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from customers.models import Customer
from customers.services import get_or_create_counter_customer
from orders.models import Order, PickupLocation
from orders.services.losse_bon import losse_bon_of_none, losse_bon_orders, losse_bon_voor
from products.models import PriceCategory


class LosseBonServiceTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        wholesale = PriceCategory.objects.create(
            tenant=self.tenant, slug="wholesale", name="Groothandel", display_incl_vat=True
        )
        self.klant = Customer.objects.create(
            tenant=self.tenant, name="Annemiek", email="a@example.com", price_category=wholesale
        )
        self.afhaal = Order.objects.create(
            tenant=self.tenant,
            customer=self.klant,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            pickup_location=PickupLocation.objects.create(tenant=self.tenant, name="Winkel"),
            fulfilment_type="pickup",
            payment_method="mollie",
            total=Decimal("14.00"),
            order_number="KRS-TEST-2077",
        )

    def test_klant_prijs_en_notitie_van_de_afhaalorder(self) -> None:
        bon = losse_bon_voor(self.tenant, self.afhaal.pk)
        self.assertEqual(bon.customer, self.klant)
        self.assertEqual(bon.price_category_slug, "wholesale")
        self.assertIsNone(bon.account)
        self.assertEqual(bon.notes, "Extra bij KRS-TEST-2077")
        self.assertEqual(bon.extra_bij, "KRS-TEST-2077")

    def test_orders_alleen_eigen_tenant(self) -> None:
        self.assertIn(self.afhaal, losse_bon_orders(self.tenant))
        self.assertNotIn(self.afhaal, losse_bon_orders(self.other_tenant))

    def test_order_van_andere_tenant_weigert(self) -> None:
        with self.assertRaises(ValueError):
            losse_bon_voor(self.other_tenant, self.afhaal.pk)

    def test_geannuleerde_order_weigert(self) -> None:
        self.afhaal.status = "cancelled"
        self.afhaal.save(update_fields=["status"])
        with self.assertRaises(ValueError):
            losse_bon_voor(self.tenant, self.afhaal.pk)

    def test_toonbankorder_weigert(self) -> None:
        self.afhaal.fulfilment_type = "counter"
        self.afhaal.save(update_fields=["fulfilment_type"])
        with self.assertRaises(ValueError):
            losse_bon_voor(self.tenant, self.afhaal.pk)

    def test_systeemklant_weigert(self) -> None:
        self.afhaal.customer = get_or_create_counter_customer(self.tenant)
        self.afhaal.save(update_fields=["customer"])
        with self.assertRaises(ValueError):
            losse_bon_voor(self.tenant, self.afhaal.pk)

    def test_of_none(self) -> None:
        self.assertIsNone(losse_bon_of_none(self.tenant, None))
        bon = losse_bon_of_none(self.tenant, self.afhaal.pk)
        self.assertIsNotNone(bon)
