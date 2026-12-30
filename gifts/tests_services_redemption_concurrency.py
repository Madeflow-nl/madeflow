"""Echte afzonderlijke PostgreSQL-transacties: één code, twee gelijktijdige bestellingen."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless

from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.issuance import issue_signup_gift
from gifts.services.quote import GiftCredential, GiftQuoteError
from gifts.services.redemption import prepare_gift_redemption
from orders.models import Order, PickupLocation
from orders.services.order_create import create_order
from products.models import PriceCategory, Product, VatCategory


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
class GiftRedemptionConcurrencyTests(FrozenTimeMixin, TransactionTestCase):
    # Bewust schone DB: fixtures moeten gecommit zichtbaar zijn voor andere connecties.
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(name="Race", slug="giftrace", domain="giftrace.test")
        vat = VatCategory.objects.create(
            tenant=self.tenant, slug="laag", name="Laag", rate=Decimal("0.09")
        )
        PriceCategory.objects.create(
            tenant=self.tenant,
            slug="retail",
            name="Retail",
            display_incl_vat=True,
            is_default=True,
        )
        product = Product.objects.create(
            tenant=self.tenant,
            name="Broodje als cadeautje",
            vat_category=vat,
            is_active=True,
            hide_from_webshop=True,
        )
        campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="cadeau",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.grant, _ = issue_signup_gift(self.tenant, campaign.pk, "sam@example.com")
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.customers = [
            Customer.objects.create(tenant=self.tenant, name=name, email=f"{name}@example.com")
            for name in ("anne", "noor")
        ]

    def _order(self, customer: Customer, barrier: Barrier) -> int | None:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '3s'")
            redemption = prepare_gift_redemption(self.tenant, GiftCredential(code=self.grant.code))
            barrier.wait(timeout=5)
            order, _token = create_order(
                customer=customer,
                lines=[],
                fulfilment_type="pickup",
                payment_method="",
                tenant=self.tenant,
                pickup_date=timezone.localdate() + timedelta(days=3),
                pickup_location=self.location,
                skip_capacity_check=True,
                gift=redemption,
            )
            return order.pk
        except GiftQuoteError:
            return None
        finally:
            connections.close_all()

    def test_two_orders_with_same_code_give_one_order_and_one_redeem(self) -> None:
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self._order, customer, barrier) for customer in self.customers]
            results = [future.result(timeout=15) for future in futures]
        winners = [result for result in results if result is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)
        grant = GiftGrant.objects.get(pk=self.grant.pk)
        self.assertEqual(grant.order_id, winners[0])
        # De verliezer wacht op de rijlock (redeem_gift_into_order) en rolt terug.
        self.assertIsNotNone(grant.order_line_id)
