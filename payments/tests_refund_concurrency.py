"""PostgreSQL: contant teruggeven en providerrefund delen hetzelfde saldo."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event
from typing import Any
from unittest import skipUnless
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.db import close_old_connections, connection, transaction
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from kassa.services.afhaal_edit import record_pickup_cash_refund
from orders.models import Order
from payments.models import Payment, Refund
from payments.refund_service import RefundService
from payments.services import PaymentService
from products.models import PriceCategory


@skipUnless(connection.vendor == "postgresql", "PostgreSQL-rijlocks vereist")
class RefundConcurrencyTests(TransactionTestCase):
    def setUp(self) -> None:
        self.tenant = Tenant.objects.create(
            name="Refund concurrent", slug="refund-concurrent", mollie_api_key="test_local_refund"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=Customer.objects.create(tenant=self.tenant, name="Refund test"),
            order_date=timezone.now(),
            status="processing",
            fulfilment_type="pickup",
            total=Decimal("7.00"),
            payment_method="mollie",
            order_number="LOCK-REFUND",
        )
        self.payment = Payment.objects.create(
            order=self.order, amount=Decimal("10.00"), status="paid", mollie_payment_id="tr_lock"
        )

    def _parallel_cash(self, *, webhook: bool) -> None:
        payment_locked = Event()

        def observe(execute: Any, sql: str, params: Any, many: bool, context: Any) -> Any:
            result = execute(sql, params, many, context)
            if 'FROM "payments_payment"' in sql and "FOR " in sql:
                payment_locked.set()
            return result

        def invoke() -> None:
            close_old_connections()
            try:
                with connection.execute_wrapper(observe):
                    if webhook:
                        PaymentService(self.tenant).process_webhook("tr_lock")
                    else:
                        RefundService(self.tenant).initiate(self.payment)
            finally:
                connection.close()

        with (
            patch("payments.refund_service.MollieClient") as refund_client,
            patch("payments.services.MollieClient") as payment_client,
        ):
            remote = MagicMock(id="tr_lock", status="paid", method="ideal", paid_at=None)
            payment_client.return_value.payments.get.return_value = remote
            refund_remote = refund_client.return_value.payments.get.return_value
            refund_remote.refunds.list.return_value = []
            refund_remote.refunds.create.return_value = MagicMock(id="re_lock", status="queued")
            if webhook:
                # Een terugstorting die onderweg is telt mee in het terug-saldo. Met
                # 7 onderweg blijft er alleen 3 contant over als de bestelling op 0 staat.
                Order.objects.filter(pk=self.order.pk).update(total=Decimal("0.00"))
                Refund.objects.create(
                    payment=self.payment,
                    amount=Decimal("7"),
                    status="queued",
                    mollie_refund_id="re_lock",
                )
                refund_remote.refunds.list.return_value = [
                    MagicMock(id="re_lock", status="refunded")
                ]
            with ThreadPoolExecutor(max_workers=1) as pool:
                with transaction.atomic():
                    with connection.cursor() as cursor:
                        cursor.execute("SET LOCAL lock_timeout = '3s'")
                    Order.objects.select_for_update().get(pk=self.order.pk)
                    future = pool.submit(invoke)
                    self.assertTrue(payment_locked.wait(timeout=5))
                    record_pickup_cash_refund(
                        tenant=self.tenant,
                        order_id=self.order.pk,
                        expected_refund=Decimal("3"),
                        idempotency_key=uuid4(),
                    )
                future.result(timeout=10)
        amounts = list(Refund.objects.filter(payment=self.payment).values_list("amount", flat=True))
        self.assertEqual(sorted(amounts), [Decimal("3"), Decimal("7")])
        if webhook:
            self.order.refresh_from_db()
            self.assertIsNotNone(self.order.refunded_at)

    def test_contante_refund_en_initiate_blokkeren_elkaar_niet(self) -> None:
        self._parallel_cash(webhook=False)

    def test_contante_refund_en_webhook_blokkeren_elkaar_niet(self) -> None:
        self._parallel_cash(webhook=True)
