"""Parallelle POS-reservering per order en terminal."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Event, Lock
from unittest.mock import MagicMock, patch
from uuid import UUID, uuid4

from django.contrib.auth.models import User
from django.db import close_old_connections
from django.test import TransactionTestCase
from django.utils import timezone

from core.models import Tenant
from customers.models import Customer
from kassa.models import KassaTrustedDevice
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment
from payments.services_terminal import POS_METHOD, PosPaymentError, create_pos_payment
from products.models import PriceCategory

_CLIENT = "payments.services.MollieClient"
_WEBHOOK = "https://kassa.pos-parallel.test/api/payments/webhook/"


class ParallelPosPaymentTests(TransactionTestCase):
    reset_sequences = True

    def setUp(self) -> None:
        self.tenant = Tenant.objects.create(
            name="Parallel POS",
            slug="parallel-pos",
            domain="parallel-pos.test",
            mollie_api_key="test_parallel_pos_key",
        )
        PriceCategory.objects.create(
            tenant=self.tenant,
            name="Retail",
            slug="retail",
            display_incl_vat=True,
            is_default=True,
        )
        user = User.objects.create_user("parallel-pos-user")
        customer = Customer.objects.create(
            tenant=self.tenant, name="Parallel POS klant", email="parallel-pos@example.com"
        )
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_parallel",
        )
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=user,
            device_token_hash="parallel-pos-device",
            selected_terminal=self.terminal,
        )
        self.customer = customer
        self.order = self._order("POS-PAR-1")

    def _order(self, number: str) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-09-10",
            order_number=number,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def _call(self, key: UUID, *, order: Order | None = None) -> Payment:
        return create_pos_payment(
            order=order or self.order,
            device=self.device,
            webhook_url=_WEBHOOK,
            idempotency_key=key,
        )

    @patch(_CLIENT)
    def test_parallel_dezelfde_key_deelt_een_intentie(self, mock_client_cls: MagicMock) -> None:
        key = uuid4()
        first_at_provider = Event()
        second_at_provider = Event()
        first_finished = Event()
        call_lock = Lock()
        call_number = 0
        client = MagicMock()

        def provider_create(*args: object, **kwargs: object) -> MagicMock:
            nonlocal call_number
            with call_lock:
                call_number += 1
                current = call_number
            if current == 1:
                first_at_provider.set()
                second_at_provider.wait(timeout=5)
            else:
                second_at_provider.set()
                first_finished.wait(timeout=5)
            return MagicMock(id="tr_pos_parallel")

        client.payments.create.side_effect = provider_create
        mock_client_cls.return_value = client

        def invoke(*, first: bool) -> Payment:
            close_old_connections()
            try:
                return self._call(key, order=Order.objects.get(pk=self.order.pk))
            finally:
                if first:
                    first_finished.set()
                close_old_connections()

        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(invoke, first=True)
            self.assertTrue(first_at_provider.wait(timeout=5))
            second = pool.submit(invoke, first=False)
            results = [first.result(), second.result()]

        self.assertEqual(results[0].pk, results[1].pk)
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 1)
        keys = [call.kwargs["idempotency_key"] for call in client.payments.create.call_args_list]
        self.assertEqual(set(keys), {str(key)})

    @patch(_CLIENT)
    def test_tweede_order_op_dezelfde_terminal_blokkeert_atomair(
        self, mock_client_cls: MagicMock
    ) -> None:
        first_at_provider = Event()
        release_provider = Event()
        client = MagicMock()

        def provider_create(*args: object, **kwargs: object) -> MagicMock:
            first_at_provider.set()
            release_provider.wait(timeout=5)
            return MagicMock(id="tr_eerste_terminal")

        client.payments.create.side_effect = provider_create
        mock_client_cls.return_value = client
        tweede_order = self._order("POS-PAR-2")

        with ThreadPoolExecutor(max_workers=1) as pool:
            first = pool.submit(self._call, uuid4())
            self.assertTrue(first_at_provider.wait(timeout=5))
            try:
                with self.assertRaises(PosPaymentError):
                    self._call(uuid4(), order=tweede_order)
            finally:
                release_provider.set()
            first.result()

        self.assertEqual(client.payments.create.call_count, 1)
        self.assertEqual(
            Payment.objects.filter(
                method=POS_METHOD, status="pending", provider_creation_status="submitted"
            ).count(),
            1,
        )
