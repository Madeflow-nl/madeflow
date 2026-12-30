"""Betaalstatus van een mollie-order volgt de echte betaling (11 dec 2026).

Betaalverzoek-orders lazen "Betaald" op order-detail en pakbon terwijl ze nog wachtten.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.urls import reverse
from django.utils import timezone

from core.test_base import MadeFlowTestCase
from orders.models import Order
from payments.models import Payment


class MollieBetaalstatusTests(MadeFlowTestCase):
    def _order(self, **kwargs: Any) -> Order:
        velden: dict[str, Any] = {
            "tenant": self.tenant,
            "customer": self.customer,
            "status": "pending",
            "payment_method": "mollie",
            "order_date": timezone.now(),
            "total": Decimal("110.00"),
        }
        velden.update(kwargs)
        return Order.objects.create(**velden)

    def test_betaalverzoek_wacht(self) -> None:
        order = self._order(payment_link_url="https://paymentlink.mollie.com/x")
        self.assertEqual(order.packing_slip_payment_text, "Betaalverzoek verstuurd")
        self.assertFalse(order.is_paid)

    def test_webshop_checkout_niet_afgemaakt(self) -> None:
        self.assertEqual(self._order().packing_slip_payment_text, "Nog niet betaald")

    def test_geannuleerd_of_mislukt_zonder_betaling(self) -> None:
        for status in ("cancelled", "failed"):
            with self.subTest(status=status):
                order = self._order(status=status)
                self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")

    def test_betaald_met_payment(self) -> None:
        order = self._order(payment_link_url="https://paymentlink.mollie.com/x")
        Payment.objects.create(
            order=order, status="paid", amount=Decimal("110.00"), method="mollie"
        )
        self.assertEqual(order.packing_slip_payment_text, "Betaald")

    def test_open_payment_telt_niet(self) -> None:
        order = self._order()
        Payment.objects.create(order=order, status="open", amount=Decimal("110.00"))
        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")

    def test_voorbij_pending_zonder_payment_blijft_betaald(self) -> None:
        """Import: betaald bij het oude systeem, geen Payment-rij."""
        for status in ("processing", "ready_pickup", "completed"):
            with self.subTest(status=status):
                order = self._order(status=status, import_reference="woo-1")
                self.assertEqual(order.packing_slip_payment_text, "Betaald")

    def test_voorbij_pending_zonder_payment_en_zonder_import_niet_betaald(self) -> None:
        """Geen import en geen betaling: niet stil "Betaald" (lege created_via telt niet)."""
        order = self._order(status="completed", created_via="")
        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")
        self.assertFalse(order.is_paid)

    def test_order_detail_toont_wachtende_status(self) -> None:
        order = self._order(payment_link_url="https://paymentlink.mollie.com/x")
        response = self.client.get(reverse("orders:detail", kwargs={"order_id": order.pk}))
        tekst = response.content.decode()
        self.assertIn("Betaalverzoek verstuurd", tekst)
        self.assertNotIn('order-detail-payment-card__status">Betaald<', tekst)


class GedeeldeBetaaldBronTests(MollieBetaalstatusTests):
    """MIDDEL 6: detail, pakbon, bestellijst en kassa lezen dezelfde bron."""

    def _lijst(self, order: Order) -> dict[str, object]:
        from orders.services.order_list_payload import _payment_fields

        return _payment_fields(order)

    def test_import_overal_betaald(self) -> None:
        order = self._order(status="completed", created_via="", import_reference="woo-1")
        self.assertTrue(order.is_paid)
        self.assertEqual(order.outstanding_balance, Decimal("0"))
        self.assertEqual(order.packing_slip_payment_text, "Betaald")
        self.assertEqual(self._lijst(order)["payment_label"], "Betaald")

    def test_gratis_order_niet_nog_te_betalen(self) -> None:
        order = self._order(status="processing", created_via="webshop", total=Decimal("0"))
        self.assertTrue(order.is_paid)
        self.assertEqual(self._lijst(order)["payment_label"], "Betaald")
        self.assertEqual(self._lijst(order)["payment_outstanding"], "")

    def test_opgehoogde_gratis_order_blijft_te_innen(self) -> None:
        """Gratis geactiveerd, daarna opgehoogd (zoals KRS-2026-2712): niet stil betaald."""
        order = self._order(status="processing", created_via="webshop", total=Decimal("0"))
        order.total = Decimal("48.00")
        order.save(update_fields=["total"])
        order = Order.objects.get(pk=order.pk)
        self.assertFalse(order.is_paid)
        self.assertEqual(order.outstanding_balance, Decimal("48.00"))
        self.assertEqual(order.packing_slip_payment_text, "Nog niet betaald")
        self.assertEqual(self._lijst(order)["payment_label"], "Nog te betalen")
        self.assertEqual(self._lijst(order)["payment_outstanding"], "48,00")

    def test_pending_en_geannuleerd_nooit_voldaan_zonder_betaling(self) -> None:
        for status in ("pending", "cancelled", "failed"):
            with self.subTest(status=status):
                order = self._order(status=status, import_reference="woo-1")
                self.assertFalse(order.mollie_voldaan_zonder_payment)
                self.assertFalse(order.is_paid)

    def test_refunded_met_betaling_blijft_betaald(self) -> None:
        """Laag 7 niet slechter: een terugbetaalde mollie-order met Payment leest als voorheen."""
        order = self._order(status="refunded", created_via="webshop")
        Payment.objects.create(
            order=order, status="paid", amount=Decimal("110.00"), method="mollie"
        )
        order = Order.objects.get(pk=order.pk)
        self.assertTrue(order.is_paid)
        self.assertEqual(order.packing_slip_payment_text, "Betaald")

    def test_andere_betaalwijze_ongemoeid(self) -> None:
        order = self._order(status="completed", payment_method="cod", import_reference="woo-1")
        self.assertFalse(order.mollie_voldaan_zonder_payment)
        self.assertEqual(order.packing_slip_payment_text, "Te voldoen bij afhalen")
