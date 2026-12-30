"""Bevestigingspagina van een demo-bakkerij: geen belofte van een mail die niet komt.

Een demo-bakkerij verstuurt bewust geen mail (``order_status``: ``if order.tenant.is_demo``).
De pagina mag dan niet zeggen dat er een bevestiging is verstuurd.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


@override_settings(ROOT_URLCONF="shop.urls")
class ConfirmationDemoTests(MadeFlowTestCase):
    def _pagina(self) -> str:
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Winkel", address="X 1")
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("4.00"),
            billing_email="klant@example.com",
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=locatie,
        )
        OrderLine.objects.create(
            order=order,
            product=Product.objects.create(name="Voorbeeldbrood", tenant=self.tenant),
            quantity=1,
            unit_price=Decimal("4.00"),
            total_price=Decimal("4.00"),
            total_tax=Decimal("0.33"),
            tax_rate=Decimal("0.09"),
        )
        return Client().get(f"/bevestiging/{order.tracking_token}/").content.decode()

    def test_gewone_bakkerij_meldt_de_bevestigingsmail(self) -> None:
        self.assertIn("Een bevestiging is verstuurd", self._pagina())

    def test_demo_bakkerij_belooft_geen_mail(self) -> None:
        self.tenant.is_demo = True
        self.tenant.save(update_fields=["is_demo"])

        html = self._pagina()

        self.assertNotIn("Een bevestiging is verstuurd", html)
        self.assertIn("Voorbeeldbrood", html)
