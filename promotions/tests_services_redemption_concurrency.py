"""Echte afzonderlijke PostgreSQL-transacties: één code, één e-mailadres, twee gelijktijdige orders."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, connections
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from core.test_base import FrozenTimeMixin
from customers.models import Customer
from orders.models import Order, PickupLocation
from orders.services.order_create import OrderLineInput, create_order
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from promotions.models import PromoCode, PromoRedemption
from promotions.services.redemption import PromoError, prepare_promo_redemption


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
class PromoRedemptionConcurrencyTests(FrozenTimeMixin, TransactionTestCase):
    # Bewust schone DB: fixtures moeten gecommit zichtbaar zijn voor andere connecties.
    def setUp(self) -> None:
        super().setUp()
        # Geen broker in deze test: mails (on_commit) niet echt bij Celery inplannen.
        mail = patch("notifications.email_queue.enqueue.send_email_task")
        mail.start()
        self.addCleanup(mail.stop)
        self.tenant = Tenant.objects.create(
            name="Race", slug="promorace", domain="promorace.test", promo_codes_enabled=True
        )
        vat = VatCategory.objects.create(
            tenant=self.tenant, slug="laag", name="Laag", rate=Decimal("0.09")
        )
        category = PriceCategory.objects.create(
            tenant=self.tenant,
            slug="retail",
            name="Retail",
            display_incl_vat=True,
            is_default=True,
        )
        reward = Product.objects.create(
            tenant=self.tenant, name="Tarwebloem", vat_category=vat, is_active=True
        )
        self.brood = Product.objects.create(
            tenant=self.tenant, name="Desem", vat_category=vat, is_active=True
        )
        ProductPrice.objects.create(product=self.brood, category=category, price=Decimal("10.00"))
        PromoCode.objects.create(
            tenant=self.tenant,
            code="GRAANBROEDERS5",
            reward_product=reward,
            min_amount_incl=Decimal("5.00"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=10),
            is_active=True,
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Anne", email="anne@example.com"
        )

    def _order(
        self, barrier: Barrier, email: str = "anne@example.com", code: str = "GRAANBROEDERS5"
    ) -> int | None:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '3s'")
            promo = prepare_promo_redemption(self.tenant, code, email, payment_method="cod")
            barrier.wait(timeout=5)
            order, _token = create_order(
                customer=self.customer,
                lines=[OrderLineInput(product_id=self.brood.pk, quantity=1)],
                fulfilment_type="pickup",
                payment_method="cod",
                tenant=self.tenant,
                pickup_date=timezone.localdate() + timedelta(days=3),
                pickup_location=self.location,
                skip_capacity_check=True,
                promo=promo,
            )
            return order.pk
        except PromoError:
            return None
        finally:
            connections.close_all()

    def test_two_orders_same_email_give_one_redemption(self) -> None:
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self._order, barrier) for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        winners = [result for result in results if result is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)
        self.assertEqual(PromoRedemption.objects.filter(tenant=self.tenant).count(), 1)

    def test_last_place_goes_to_exactly_one_of_two_orders(self) -> None:
        PromoCode.objects.filter(tenant=self.tenant).update(max_uses=1)
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(self._order, barrier, email)
                for email in ("anne@example.com", "bert@example.com")
            ]
            results = [future.result(timeout=15) for future in futures]
        self.assertEqual(len([result for result in results if result is not None]), 1)
        self.assertEqual(PromoRedemption.objects.filter(tenant=self.tenant).count(), 1)

    def test_discount_code_two_orders_same_email_give_one_discount(self) -> None:
        PromoCode.objects.create(
            tenant=self.tenant,
            code="EURO2",
            kind=PromoCode.KIND_EUR,
            discount_amount=Decimal("2.00"),
            min_amount_incl=Decimal("0"),
            starts_at=timezone.now() - timedelta(days=1),
            ends_at=timezone.now() + timedelta(days=10),
            is_active=True,
        )
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self._order, barrier, code="EURO2") for _ in range(2)]
            results = [future.result(timeout=15) for future in futures]
        winners = [result for result in results if result is not None]
        self.assertEqual(len(winners), 1)
        self.assertEqual(Order.objects.filter(tenant=self.tenant).count(), 1)
        redemption = PromoRedemption.objects.get(tenant=self.tenant)
        self.assertEqual(redemption.discount_incl, Decimal("2.00"))
