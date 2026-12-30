"""Bevestiging bij recepten per mail (COMMIT_09, docs/features/digitale-download.md).

Alleen recepten: geen tijdlijn met klaarmaken of ophalen, wel "elk recept in een eigen
mail". Gemengd: de gewone tijdlijn plus een regel dat de recepten apart komen, en
dezelfde regel in de bevestigingsmail.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import Client, override_settings
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from notifications.context.order_lifecycle import build_order_confirmation_context
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


@override_settings(ROOT_URLCONF="shop.urls")
class ConfirmationDigitaalTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.recept = Product.objects.create(
            name="Speltbrood, recept", tenant=self.tenant, is_digitaal=True
        )
        self.brood = Product.objects.create(name="Speltbrood", tenant=self.tenant)
        self.anon = Client()

    def _order(self, producten: list[Product], **kwargs: object) -> Order:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "fulfilment_type": "digital",
            "order_date": timezone.now(),
            "total": Decimal("0.00"),
            "billing_email": "klant@example.com",
        }
        defaults.update(kwargs)
        order = Order.objects.create(**defaults)
        for product in producten:
            OrderLine.objects.create(
                order=order,
                product=product,
                quantity=1,
                unit_price=Decimal("0"),
                total_price=Decimal("0"),
                total_tax=Decimal("0"),
                tax_rate=Decimal("0.09"),
            )
        return order

    def _gemengd(self) -> Order:
        locatie = PickupLocation.objects.create(tenant=self.tenant, name="Winkel", address="X 1")
        return self._order(
            [self.brood, self.recept],
            status="processing",
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=3),
            pickup_location=locatie,
        )

    def test_alleen_recepten_zonder_tijdlijn(self) -> None:
        order = self._order([self.recept])
        html = self.anon.get(f"/bevestiging/{order.tracking_token}/").content.decode()
        self.assertIn("Je recepten zijn verstuurd naar", html)
        self.assertNotIn("Een bevestiging is verstuurd", html)
        self.assertIn("klant@example.com", html)
        self.assertNotIn("We maken het klaar", html)
        self.assertNotIn("Bezorging", html)
        self.assertNotIn("Zet in je agenda", html)

    def test_gemengd_met_regel_over_recepten(self) -> None:
        order = self._gemengd()
        html = self.anon.get(f"/bevestiging/{order.tracking_token}/").content.decode()
        self.assertIn("We maken het klaar", html)
        self.assertIn("Je recepten komen in aparte mails", html)

    def test_gewone_bestelling_zonder_receptregel(self) -> None:
        order = self._order(
            [self.brood],
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=3),
        )
        html = self.anon.get(f"/bevestiging/{order.tracking_token}/").content.decode()
        self.assertNotIn("Je recepten komen in aparte mails", html)

    def test_bevestigingsmail_gemengd_heeft_receptregel(self) -> None:
        self.assertTrue(build_order_confirmation_context(self._gemengd())["heeft_recepten"])
        brood = self._order(
            [self.brood],
            fulfilment_type="pickup",
            pickup_date=timezone.localdate() + timedelta(days=3),
        )
        self.assertFalse(build_order_confirmation_context(brood)["heeft_recepten"])
