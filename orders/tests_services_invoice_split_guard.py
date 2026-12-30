"""Tests: een splitsing mag de omzet niet dubbel op een factuur zetten."""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone

from core.exceptions import InvoiceValidationError
from core.test_base import MadeFlowTestCase
from orders.models import Invoice, Order
from orders.services.invoice_service import _reject_split_orders, create_invoice_for_orders


class SplitGuardTests(MadeFlowTestCase):
    def _order(self, **extra: Any) -> Order:
        fields: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "completed",
            "order_date": timezone.now(),
            "completed_at": timezone.now(),
            "total": Decimal("12.50"),
            "payment_method": "mollie",
        }
        return Order.objects.create(**(fields | extra))

    def test_moeder_wordt_geweigerd(self) -> None:
        with self.assertRaisesMessage(InvoiceValidationError, "gesplitste bestelling"):
            _reject_split_orders([self._order(is_split_parent=True)])

    def test_kind_dat_via_de_moeder_is_betaald_wordt_geweigerd(self) -> None:
        kind = self._order(paid_via_split_parent=True)
        with self.assertRaisesMessage(InvoiceValidationError, "al betaald via de hoofdbestelling"):
            _reject_split_orders([self._order(), kind])

    def test_gewone_bestelling_en_onbetaald_kind_mogen_door(self) -> None:
        moeder = self._order(is_split_parent=True, payment_method="on_account")
        kind = self._order(split_parent=moeder, payment_method="on_account")
        _reject_split_orders([self._order(), kind])

    def test_elke_weg_naar_een_factuur_stuit_op_de_weigering(self) -> None:
        """Knop, download, klantscherm, retour en automatische factuur komen hier samen."""
        kind = self._order(paid_via_split_parent=True)
        with self.assertRaises(InvoiceValidationError):
            create_invoice_for_orders([kind], tenant=self.tenant)
        kind.refresh_from_db()
        self.assertIsNone(kind.invoice)
        self.assertEqual(Invoice.objects.count(), 0)
