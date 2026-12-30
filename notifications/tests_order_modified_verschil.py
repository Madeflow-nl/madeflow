"""Wijzigingsmail noemt het teruggestorte verschil na verlagen (beide routes)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from notifications.context._helpers import _verschil_terug
from notifications.context.order_changes import build_order_modified_context
from notifications.email_queue._renderers import render_order_modified
from orders.models import Order, PickupLocation
from payments.models import Payment, Refund

ZIN = "wordt via Mollie naar je rekening teruggestort"


class WijzigingsmailVerschilTests(FrozenTimeMixin, MadeFlowTestCase):
    # Vaste klok: de afhaaldatum is "morgen" en hangt anders af van de dag van de testrun.
    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "info@example.com"
        self.tenant.save()
        BrandKit.load(self.tenant)
        location = PickupLocation.objects.create(tenant=self.tenant, name="Shop", address="X 1")
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            order_date=timezone.now(),
            total=Decimal("21.50"),
            payment_method="mollie",
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=location,
        )
        self.betaling = Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("28.50"), mollie_payment_id="tr_een"
        )

    def _refund(self, status: str = "pending", soort: str = "verschil") -> Refund:
        return Refund.objects.create(
            payment=self.betaling,
            amount=Decimal("7.00"),
            status=status,
            metadata={"soort": soort} if soort else {},
        )

    def test_zonder_refund_geen_zin(self) -> None:
        self.assertEqual(_verschil_terug(self.order), "")
        _, html, _, _ = render_order_modified(self.tenant.id, {"order_id": self.order.id})
        self.assertNotIn(ZIN, html)

    def test_lopende_verschil_refund_staat_in_beide_routes(self) -> None:
        self._refund()
        self.assertEqual(build_order_modified_context(self.order)["verschil_terug"], "7,00")
        _, html, plain, _ = render_order_modified(self.tenant.id, {"order_id": self.order.id})
        self.assertIn("Het verschil van <strong>&euro; 7,00</strong>", html)
        self.assertIn(ZIN, plain)

    def test_mislukte_of_andere_refund_geen_zin(self) -> None:
        self._refund(status="failed")
        self._refund(soort="")
        self.assertEqual(_verschil_terug(self.order), "")

    def test_oude_verschil_refund_hoort_niet_in_een_latere_mail(self) -> None:
        refund = self._refund()
        Refund.objects.filter(pk=refund.pk).update(created_at=timezone.now() - timedelta(hours=2))
        self.assertEqual(_verschil_terug(self.order), "")
