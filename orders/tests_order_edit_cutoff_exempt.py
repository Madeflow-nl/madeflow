"""Tests: backoffice-line-edit is NIET cutoff-gebonden (regressie-fix).

Achtergrond: na de cutoff-guardrail (COMMIT_9) kon de balie geen regel meer
toevoegen aan een online-betaalde (mollie) order waarvan de bestel-cutoff
verstreken was. De cutoff is bedoeld als rem op klant-self-service;
baliepersoneel moet aan de balie nog kunnen toevoegen. `can_edit` (klant-pad)
blijft wel cutoff-gebonden. Zie `docs/features/order-wijziging.md`.
"""

from __future__ import annotations

from datetime import time, timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order, OrderLine, PickupLocation
from orders.services.order_edit import OrderEditService
from products.models import Product, ProductPrice


class LineEditCutoffExemptTests(MadeFlowTestCase):
    """`can_edit_lines` negeert de cutoff op niet-terminale orders."""

    def setUp(self) -> None:
        super().setUp()
        # Actieve cutoff: pickup van morgen ligt vóór de vroegst-bestelbare
        # datum (vandaag + 2), dus cutoff is verstreken ongeacht het tijdstip.
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 2
        self.tenant.save(update_fields=["cutoff_time", "order_cutoff_days"])
        self.location = PickupLocation.objects.create(
            name="Winkel", type="shop", is_active=True, tenant=self.tenant
        )
        self.product = Product.objects.create(
            tenant=self.tenant,
            name="Brood",
            sku="BR001",
            is_active=True,
            vat_category=self.vat_laag,
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.50")
        )

    def _make_processing_order(self, *, payment_method: str = "mollie") -> Order:
        """Processing-order met pickup morgen (cutoff verstreken) en 1 regel."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_date=timezone.localdate() + timedelta(days=1),
            pickup_location=self.location,
            status="processing",
            payment_method=payment_method,
            order_date=timezone.now(),
            total=Decimal("3.50"),
        )
        OrderLine.objects.create(
            order=order,
            product=self.product,
            quantity=1,
            unit_price=Decimal("3.21"),
            total_price=Decimal("3.21"),
            total_tax=Decimal("0.29"),
            tax_rate=Decimal("0.09"),
        )
        return order

    def test_can_edit_returns_false_for_processing_past_cutoff(self) -> None:
        """Contrast/vangnet: klant-pad (`can_edit`) blijft dicht na cutoff."""
        order = self._make_processing_order()
        self.assertFalse(OrderEditService.can_edit(order))

    def test_can_edit_lines_returns_true_for_processing_mollie_past_cutoff(self) -> None:
        """Kernfix: balie mag regels bewerken op online-betaalde order na cutoff."""
        order = self._make_processing_order(payment_method="mollie")
        self.assertTrue(OrderEditService.can_edit_lines(order))

    def test_add_order_line_succeeds_for_processing_mollie_past_cutoff(self) -> None:
        """Integratie: add_order_line lukt op mollie-order met verstreken cutoff."""
        order = self._make_processing_order(payment_method="mollie")
        service = OrderEditService()
        result = service.add_order_line(order=order, product_id=self.product.id, quantity=2)
        self.assertTrue(result["success"])

    def test_can_edit_lines_returns_false_past_cutoff_with_pending_modification(self) -> None:
        """Lopende Mollie-bijbetaling blokkeert ook op het cutoff-exempte balie-pad."""
        order = self._make_processing_order(payment_method="mollie")
        order.pending_payment_id = "tr_TEST"
        order.pending_modification_data = {"lines": []}
        order.pending_modification_expires_at = timezone.now() + timedelta(minutes=15)
        order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )
        self.assertFalse(OrderEditService.can_edit_lines(order))
