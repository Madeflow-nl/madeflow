"""Echte afzonderlijke PostgreSQL-transacties: twee kassa's wisselen tegelijk dezelfde bon in."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier
from unittest import skipUnless
from uuid import uuid4

from django.db import connection, connections
from django.test import TransactionTestCase

from core.constants import GIFT_VOUCHER_METHOD
from core.models import Tenant
from orders.models import Order
from orders.services.counter_order import create_counter_order
from payments.models import Payment
from products.models import PriceCategory, Product, ProductPrice, VatCategory
from vouchers.models import GiftVoucher, GiftVoucherMutation
from vouchers.services.redemption import VoucherError, redeem_voucher
from vouchers.tests_hulp import maak_bon

CODE = "7K2M-9XQP-4HTD"


@skipUnless(connection.vendor == "postgresql", "Echte rijlocks vereisen PostgreSQL")
class VoucherRedemptionConcurrencyTests(TransactionTestCase):
    # Bewust schone DB: fixtures moeten gecommit zichtbaar zijn voor andere connecties.
    def setUp(self) -> None:
        super().setUp()
        self.tenant = Tenant.objects.create(
            name="Race", slug="bonrace", domain="bonrace.test", gift_vouchers_enabled=True
        )
        vat = VatCategory.objects.create(
            tenant=self.tenant, slug="laag", name="Laag", rate=Decimal("0.09")
        )
        category = PriceCategory.objects.create(
            tenant=self.tenant, slug="retail", name="Retail", display_incl_vat=True, is_default=True
        )
        coupe = Product.objects.create(
            tenant=self.tenant, name="Coupe", vat_category=vat, is_active=True
        )
        ProductPrice.objects.create(product=coupe, category=category, price=Decimal("10.00"))
        self.orders = [
            create_counter_order(
                tenant=self.tenant,
                lines=[{"product_id": coupe.pk, "quantity": 1}],
                idempotency_key=uuid4(),
                payment_method="not_paid",
            )
            for _ in range(2)
        ]
        self.bedrag = self.orders[0].total
        # Op de bon staat precies genoeg voor één van de twee bestellingen.
        self.bon = maak_bon(self.tenant, CODE, str(self.bedrag))

    def _wissel_in(self, barrier: Barrier, order: Order) -> bool:
        try:
            with connection.cursor() as cursor:
                cursor.execute("SET lock_timeout = '3s'")
            barrier.wait(timeout=5)
            redeem_voucher(order=order, code=CODE)
            return True
        except VoucherError:
            return False
        finally:
            connections.close_all()

    def test_twee_kassas_tegelijk_op_een_bon_voor_een_bestelling_een_wint(self) -> None:
        barrier = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            uitkomsten = list(pool.map(lambda o: self._wissel_in(barrier, o), self.orders))
        self.assertEqual(sorted(uitkomsten), [False, True])
        self.assertEqual(GiftVoucher.objects.get(pk=self.bon.pk).balance, Decimal("0.00"))
        betalingen = Payment.objects.filter(method=GIFT_VOUCHER_METHOD, status="paid")
        self.assertEqual([p.amount for p in betalingen], [self.bedrag])
        self.assertEqual(GiftVoucherMutation.objects.filter(voucher=self.bon).count(), 1)

    def test_twee_keer_tegelijk_op_dezelfde_bestelling_betaalt_een_keer(self) -> None:
        self.bon.initial_amount = self.bon.balance = self.bedrag * 2
        self.bon.save(update_fields=["initial_amount", "balance"])
        barrier = Barrier(2)
        order = self.orders[0]
        with ThreadPoolExecutor(max_workers=2) as pool:
            uitkomsten = list(pool.map(lambda _i: self._wissel_in(barrier, order), range(2)))
        self.assertEqual(sorted(uitkomsten), [False, True])
        self.assertEqual(GiftVoucher.objects.get(pk=self.bon.pk).balance, self.bedrag)
