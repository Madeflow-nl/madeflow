"""Aanvullende factuur op de schermen: factuurdetail heen en terug, bestelling (COMMIT_4b)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.urls import reverse
from django.utils import timezone

from core.test_base import FrozenTimeMixin
from orders.models import Invoice, Order

from .tests_order_detail_action_bar import ActionBarTestBase


class AanvullingSchermTests(FrozenTimeMixin, ActionBarTestBase):
    def _factuur(self, nummer: str, **extra: object) -> Invoice:
        return Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=nummer,
            invoice_date=timezone.localdate(),
            due_date=timezone.localdate() + timedelta(days=14),
            total_excl_vat=Decimal("10.09"),
            total_vat=Decimal("0.91"),
            total_incl_vat=Decimal("11.00"),
            line_items=[],
            sent_at=timezone.now(),
            **extra,
        )

    def setUp(self) -> None:
        super().setUp()
        self.order: Order = self._create_order(status="processing")
        self.origineel = self._factuur("MF-TEST-ORIG-1")
        self.order.invoice = self.origineel
        self.order.save(update_fields=["invoice"])
        self.aanvulling = self._factuur("MF-TEST-AANV-1", aanvulling_op=self.origineel)

    def _detail(self, factuur: Invoice) -> str:
        response = self.client.get(reverse("orders:invoice_detail", args=[factuur.pk]))
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_aanvulling_noemt_het_origineel_en_de_bestelling(self) -> None:
        html = self._detail(self.aanvulling)
        self.assertIn("data-aanvulling-op", html)
        self.assertIn(reverse("orders:invoice_detail", args=[self.origineel.pk]), html)
        self.assertIn(self.order.order_number or "", html)

    def test_origineel_toont_zijn_aanvullingen(self) -> None:
        html = self._detail(self.origineel)
        self.assertIn("data-aanvullingen", html)
        self.assertIn(self.aanvulling.invoice_number, html)
        self.assertNotIn("data-aanvulling-op", html)

    def test_bestelling_toont_de_aanvullingen(self) -> None:
        html = self._get_html(self.order)
        self.assertIn("data-aanvullingen", html)
        self.assertIn(self.aanvulling.invoice_number, html)

    def test_zonder_aanvulling_niets_nieuws(self) -> None:
        self.aanvulling.delete()
        self.assertNotIn("data-aanvullingen", self._detail(self.origineel))
        self.assertNotIn("data-aanvullingen", self._get_html(self.order))
