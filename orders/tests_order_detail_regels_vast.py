"""Gefactureerde bestelling: de bestelregels staan alleen-lezen op het scherm.

De server weigert regelwijzigingen op een gefactureerde bestelling
(`OrderEditService.can_edit_lines`, INVOICED_LINES_LOCKED). Het scherm liet de
invoervelden toch staan; na de weigering bleven de gewijzigde aantallen zichtbaar
en leek het alsof de wijziging was opgeslagen (KRS-2026-3007, 18 dec 2026).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.utils import timezone

from core.test_base import FrozenTimeMixin
from orders.models import Invoice, Order

from .tests_order_detail_action_bar import ActionBarTestBase


class RegelsVastTests(FrozenTimeMixin, ActionBarTestBase):
    def _factureer(self, order: Order) -> Invoice:
        inv = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="MF-TEST-VAST-001",
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate() + timedelta(days=14),
            total_excl_vat=Decimal("22.94"),
            total_vat=Decimal("2.06"),
            total_incl_vat=Decimal("25.00"),
            line_items=[],
            sent_at=timezone.now(),
        )
        order.invoice = inv
        order.save(update_fields=["invoice"])
        return inv

    def test_gefactureerd_geen_bewerkknoppen(self) -> None:
        order = self._create_order(status="processing")
        inv = self._factureer(order)
        html = self._get_html(order)
        self.assertIn("data-regels-vast", html)
        self.assertIn(inv.invoice_number, html)
        self.assertNotIn("line-quantity-input", html)
        self.assertNotIn("delete-line-btn", html)
        self.assertNotIn("order-detail-sticky-save", html)
        self.assertNotIn("Wijzigingen opslaan", html)
        self.assertNotIn('@click="openProductModal()"', html)

    def test_zonder_factuur_wel_bewerkbaar(self) -> None:
        order = self._create_order(status="processing")
        html = self._get_html(order)
        self.assertNotIn("data-regels-vast", html)
        self.assertIn("line-quantity-input", html)
        self.assertIn("delete-line-btn", html)
        self.assertIn("order-detail-sticky-save", html)
        self.assertIn("Wijzigingen opslaan", html)
        self.assertIn('@click="openProductModal()"', html)
