"""Online vooruitbetaalde bestelling wijzigen: bitcoin als Mollie (koude blik golf A, should)."""

from __future__ import annotations

from decimal import Decimal

from orders.services.order_edit import OrderEditService
from orders.services.prepaid_edit import (
    ensure_plan_allowed,
    ensure_prepaid_edit_allowed,
    is_online_prepaid,
    open_after_raise,
)
from orders.tests_order_edit_lines_api import OrderLinesUpdateTestBase
from payments.models import Payment


class BitcoinEditEndpointTests(OrderLinesUpdateTestBase):
    def setUp(self) -> None:
        super().setUp()
        self.order.payment_method = "bitcoin"
        self.order.save(update_fields=["payment_method"])

    def _post(self, quantity: int) -> tuple[int, str]:
        response = self.api_client.post(
            self.lines_url,
            {"lines": [{"product_id": self.product.id, "quantity": quantity}]},
            format="json",
        )
        return response.status_code, response.content.decode()

    def _quantity(self) -> int:
        line = self.order.lines.first()
        assert line is not None
        line.refresh_from_db()
        return line.quantity

    def test_groot_verschil_geweigerd(self) -> None:
        status_code, body = self._post(8)  # +3 broden = EUR 10,50, boven de grens
        self.assertEqual(status_code, 400)
        self.assertIn("contact op met de bakker", body)
        self.assertEqual(self._quantity(), 5)

    def test_klein_verschil_contant_bij_ophalen(self) -> None:
        status_code, body = self._post(6)  # +EUR 3,50, onder de grens
        self.assertEqual(status_code, 200, body)
        self.assertIn("cash_due", body)
        self.assertEqual(self._quantity(), 6)

    def test_verlagen_geweigerd(self) -> None:
        status_code, body = self._post(3)
        self.assertEqual(status_code, 400)
        self.assertIn("annuleer", body.lower())
        self.assertEqual(self._quantity(), 5)


class StapsgewijsOphogenTests(BitcoinEditEndpointTests):
    """Kleine ophogingen tellen op: het onbetaalde deel blijft onder de online-grens."""

    def setUp(self) -> None:
        super().setUp()
        Payment.objects.create(
            order=self.order, status="paid", amount=self.order.total, method="bitcoin"
        )

    def test_tweede_kleine_ophoging_geweigerd_als_het_samen_boven_de_grens_komt(self) -> None:
        status_code, body = self._post(6)  # +EUR 3,50: onder de grens
        self.assertEqual(status_code, 200, body)
        status_code, body = self._post(7)  # samen EUR 7,00 onbetaald: boven de grens
        self.assertEqual(status_code, 400)
        self.assertIn("contact op met de bakker", body)
        self.assertEqual(self._quantity(), 6)


class StapsgewijsOphogenMollieTests(StapsgewijsOphogenTests):
    """Dezelfde regel bij Mollie: het vangnet in de service weigert de tweede stap."""

    def setUp(self) -> None:
        super().setUp()
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        self.order.payments.update(method="mollie")

    # De geërfde bitcoin-gevallen horen bij de bitcoin-klasse, niet hier.
    test_groot_verschil_geweigerd = None  # type: ignore[assignment]
    test_klein_verschil_contant_bij_ophalen = None  # type: ignore[assignment]
    test_verlagen_geweigerd = None  # type: ignore[assignment]


class OphogenBijOpenstaandeBetalingTests(BitcoinEditEndpointTests):
    """Onbetaalde Mollie-order: de open betaallink dekt alleen het oude totaal (M-01)."""

    def setUp(self) -> None:
        super().setUp()
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        Payment.objects.create(
            order=self.order,
            status="pending",
            amount=self.order.total,
            mollie_payment_id="tr_oudelink",
        )

    test_groot_verschil_geweigerd = None  # type: ignore[assignment]
    test_klein_verschil_contant_bij_ophalen = None  # type: ignore[assignment]
    test_verlagen_geweigerd = None  # type: ignore[assignment]

    def test_kleine_stapjes_tellen_op_tegen_de_open_betaling(self) -> None:
        status_code, body = self._post(6)  # +EUR 3,50: onder de grens
        self.assertEqual(status_code, 200, body)
        status_code, body = self._post(7)  # samen EUR 7,00 boven de open betaling
        self.assertEqual(status_code, 400)
        self.assertEqual(self._quantity(), 6)


class PrepaidEditServiceTests(OrderLinesUpdateTestBase):
    def test_open_after_raise_telt_de_dekking_van_een_gesplitste_moeder(self) -> None:
        self.order.paid_via_split_parent = True
        self.order.split_covered_amount = self.order.total
        self.order.save(update_fields=["paid_via_split_parent", "split_covered_amount"])
        self.assertEqual(open_after_raise(self.order, Decimal("3.50")), Decimal("3.50"))
        self.order.total += Decimal("3.50")
        self.assertEqual(open_after_raise(self.order, Decimal("3.50")), Decimal("7.00"))

    def test_open_after_raise_telt_het_hele_onbetaalde_deel(self) -> None:
        self.assertEqual(open_after_raise(self.order, Decimal("3.50")), Decimal("3.50"))
        Payment.objects.create(
            order=self.order, status="paid", amount=Decimal("10.00"), method="mollie"
        )
        self.order.refresh_from_db()
        verwacht = self.order.total + Decimal("3.50") - Decimal("10.00")
        self.assertEqual(open_after_raise(self.order, Decimal("3.50")), verwacht)

    def test_vangnet_weigert_groot_verschil_zonder_serializer(self) -> None:
        for method in ("bitcoin", "mollie"):
            with self.subTest(method=method):
                self.order.payment_method = method
                self.order.save(update_fields=["payment_method"])
                with self.assertRaisesMessage(ValueError, "contact op met de bakker"):
                    OrderEditService().update_order_lines_for_customer(
                        self.order, [(self.product.id, 8)]
                    )
                with self.assertRaisesMessage(ValueError, "Annuleer"):
                    OrderEditService().update_order_lines_for_customer(
                        self.order, [(self.product.id, 3)]
                    )

    def test_afrondpad_na_betaling_mag_wel(self) -> None:
        self.order.payment_method = "mollie"
        self.order.save(update_fields=["payment_method"])
        OrderEditService().update_order_lines_for_customer(
            self.order, [(self.product.id, 8)], cutoff_exempt=True
        )
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 8)

    def test_niet_online_betaald_vrij(self) -> None:
        self.order.payment_method = "on_account"
        self.order.save(update_fields=["payment_method"])
        self.assertFalse(is_online_prepaid(self.order))
        ensure_prepaid_edit_allowed(self.order, Decimal("-50"))
        ensure_prepaid_edit_allowed(self.order, Decimal("500"))

    def test_prijsplan_moet_bij_de_regels_passen(self) -> None:
        plan = {"lines": [{"product_id": self.product.id, "quantity": 2}], "total": "0"}
        with self.assertRaisesMessage(ValueError, "prijsplan past niet"):
            ensure_plan_allowed(self.order, plan, [(self.product.id, 3)], cutoff_exempt=True)
