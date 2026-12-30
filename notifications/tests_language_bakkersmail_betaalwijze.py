"""De bakkersmail toont de betaalwijze in de mailtaal, niet in de taal van het verzoek."""

from __future__ import annotations

from decimal import Decimal

from django.test import TestCase
from django.utils import timezone, translation

from core.models import Tenant
from customers.models import Customer
from notifications.context import build_new_order_bakery_context
from orders.models import Order


class BakkersmailBetaalwijzeTaalTests(TestCase):
    def test_betaalwijze_blijft_nederlands_onder_andere_actieve_taal(self) -> None:
        tenant = Tenant.load()
        klant = Customer.objects.create(tenant=tenant, email="k@example.com", name="Klant")
        order = Order.objects.create(
            tenant=tenant,
            customer=klant,
            status="processing",
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            total=Decimal("10.00"),
            payment_method="mollie",
            fulfilment_type="pickup",
        )
        for taal in ("nl", "en", "de", "fr"):
            with self.subTest(taal=taal), translation.override(taal):
                context = build_new_order_bakery_context(order)
                self.assertEqual(context["payment_method_display"], "Online betaling")
