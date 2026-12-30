"""Bevestigingsmail bij post zonder klantdag (docs/features/verzenden-per-post.md)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from notifications.context import bevestiging_template, build_order_confirmation_context
from notifications.email_queue._renderers import (
    render_order_confirmation,
    render_order_payment_request,
)
from notifications.exceptions import MailgunPermanent
from orders.models import Order, OrderLine, PickupLocation
from products.models import Product


class PostBevestigingTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        product = Product.objects.create(
            tenant=self.tenant, name="Pasta", is_active=True, vat_category=self.vat_laag
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            fulfilment_type="delivery",
            shipping_method="pakket",
            delivery_date=date(2026, 10, 8),
            production_date=date(2026, 10, 8),
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
            shipping_name="Anne de Vries",
            shipping_address_1="Dorpsstraat 12a",
            shipping_postcode="1234AB",
            shipping_city="Ergens",
        )
        OrderLine.objects.create(
            order=self.order,
            product=product,
            quantity=1,
            unit_price=Decimal("12.50"),
            total_price=Decimal("12.50"),
        )

    def _render(self) -> tuple[str, str, str]:
        subject, html, plain, _from = render_order_confirmation(
            self.tenant.pk, {"order_id": self.order.pk}
        )
        return subject, html, plain

    def test_post_template(self) -> None:
        self.assertEqual(bevestiging_template(self.order), "emails/order_confirmed_post.html")
        _s, html, plain = self._render()
        self.assertIn("We versturen donderdag 8 oktober", html)
        self.assertIn("versturen hem donderdag 8 oktober als pakket met PostNL", html)
        for stap in ("Besteld", "Inpakken", "Onderweg"):
            self.assertIn(stap, html)
        self.assertIn("track &amp; trace", html)
        self.assertNotIn("bezorgen op", html.lower())
        self.assertIn("donderdag 8 oktober", plain)

    def test_zonder_datum_veilige_zin(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(delivery_date=None)
        with self.assertLogs("notifications.context.order_lifecycle", level="WARNING"):
            _s, html, _p = self._render()
        self.assertIn("zo snel mogelijk", html)
        self.assertNotIn("We versturen  .", html)

    def test_betaalverzoek_ook_post(self) -> None:
        Order.objects.filter(pk=self.order.pk).update(
            payment_link_url="https://betaal.example/x", payment_method="mollie"
        )
        _s, html, _p, _f = render_order_payment_request(self.tenant.pk, {"order_id": self.order.pk})
        self.assertIn("We versturen donderdag 8 oktober", html)
        self.assertIn("Betaal nu", html)

    def test_bezorgen_met_dag_en_afhalen_ongewijzigd(self) -> None:
        self.order.shipping_method = ""
        self.assertEqual(bevestiging_template(self.order), "emails/order_confirmed_delivery.html")
        context = build_order_confirmation_context(self.order)
        self.assertNotIn("verzenddag_tekst", context)
        self.order.fulfilment_type = "pickup"
        self.order.pickup_location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel"
        )
        self.assertEqual(bevestiging_template(self.order), "emails/order_confirmed_pickup.html")

    def test_andere_tenant_geweigerd(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_confirmation(self.other_tenant.pk, {"order_id": self.order.pk})
