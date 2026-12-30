"""De leeskant van een bestelling met betaalwijze "ccv" (CCV_6a).

Een pin op een CCV-terminal: betaald zodra er een betaalde terminalbetaling aan hangt,
anders niet. Mollie, contant en losse pin gedragen zich ongewijzigd.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from django.utils import timezone, translation

from core.constants import (
    BACKOFFICE_ORDER_PAYMENT_METHODS,
    COUNTER_PAYMENT_METHODS,
    TERMINAL_PAYMENT_METHODS,
    VALID_PAYMENT_METHOD_CODES,
)
from core.test_base import MadeFlowTestCase
from notifications.context._helpers import _get_payment_display
from orders.forms import OrderCreateForm
from orders.models import Order
from payments.models import Payment
from payments.terminal_providers import _providers


class CcvLeeskantTests(MadeFlowTestCase):
    def bestelling(self, betaalwijze: str, status: str = "pending") -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            fulfilment_type="counter",
            payment_method=betaalwijze,
            total=Decimal("9.00"),
        )

    def betaling(self, order: Order, status: str, **velden: Any) -> Payment:
        return Payment.objects.create(
            order=order,
            amount=Decimal("9.00"),
            status=status,
            method="pointofsale",
            paid_at=timezone.now() if status == "paid" else None,
            **velden,
        )

    def ccv_pin(self, status: str) -> Order:
        order = self.bestelling("ccv", "completed" if status == "paid" else "pending")
        self.betaling(order, status, pos_provider="ccv", pos_reference=f"REF-{order.pk}")
        return order

    def test_betaalde_ccv_pin_telt_als_betaald_zonder_openstaand_bedrag(self) -> None:
        order = self.ccv_pin("paid")

        self.assertIs(order.is_paid, True)
        self.assertEqual(order.amount_paid, Decimal("9.00"))
        self.assertEqual(order.outstanding_balance, Decimal("0.00"))

    def test_lopende_mislukte_of_niet_bevestigde_ccv_pin_telt_niet_als_betaald(self) -> None:
        for status in ("pending", "failed", "cancelled", "expired"):
            with self.subTest(status=status):
                order = self.ccv_pin(status)

                self.assertIs(order.is_paid, False)
                self.assertEqual(order.outstanding_balance, Decimal("9.00"))
        niet_bevestigd = self.ccv_pin("pending")
        Payment.objects.filter(order=niet_bevestigd).update(pos_needs_human_at=timezone.now())
        self.assertIs(Order.objects.get(pk=niet_bevestigd.pk).is_paid, False)

    def test_ccv_bestelling_zonder_betaling_telt_niet_als_betaald(self) -> None:
        self.assertIs(self.bestelling("ccv").is_paid, False)

    def test_pakbon_zegt_betaald_bij_een_betaalde_pin_en_anders_nog_niet_betaald(self) -> None:
        with translation.override("nl"):
            self.assertEqual(self.ccv_pin("paid").packing_slip_payment_text, "Betaald")
            self.assertEqual(self.ccv_pin("pending").packing_slip_payment_text, "Nog niet betaald")
            self.assertEqual(self.bestelling("ccv").packing_slip_payment_text, "Nog niet betaald")

    def test_betaalwijze_heeft_een_label_voor_bakker_en_klant_in_elke_taal(self) -> None:
        order = self.bestelling("ccv")
        for taal, label in (
            ("nl", "Pin (extern)"),
            ("en", "Card (external)"),
            ("de", "Karte (extern)"),
        ):
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(order.payment_method_label, label)
                self.assertEqual(order.klant_betaalwijze_label, label)

    def test_bonmail_toont_geen_betaalregel_net_als_bij_contant_en_losse_pin(self) -> None:
        """Een kassa-instrument krijgt geen betaalregel; een lopende pin wel "nog te voldoen"."""
        betaald = self.ccv_pin("paid")
        self.assertEqual(_get_payment_display(betaald), {})
        self.assertEqual(_get_payment_display(self.bestelling("contant", "completed")), {})

        lopend = self.bestelling("ccv")
        Order.objects.filter(pk=lopend.pk).update(status="pending_payment")
        lopend.refresh_from_db()
        self.assertIs(_get_payment_display(lopend)["paid"], False)

    def test_mollie_pin_contant_en_cod_met_pin_lezen_ongewijzigd(self) -> None:
        mollie = self.bestelling("mollie", "completed")
        self.betaling(mollie, "paid", mollie_payment_id="tr_leeskant")
        cod = self.bestelling("cod", "completed")
        self.betaling(cod, "paid", mollie_payment_id="tr_leeskant_cod")
        with translation.override("nl"):
            self.assertIs(mollie.is_paid, True)
            self.assertIs(cod.is_paid, True)
            self.assertEqual(cod.packing_slip_payment_text, "Betaald")
            self.assertIs(self.bestelling("contant").is_paid, True)
            self.assertIs(self.bestelling("cod").is_paid, False)
            self.assertEqual(
                self.bestelling("cod").packing_slip_payment_text, "Te voldoen bij afhalen"
            )


class CcvIsNietHandmatigTeKiezenTests(MadeFlowTestCase):
    def test_elke_aanbieder_met_eigen_betaalwijze_staat_in_de_terminal_lijst(self) -> None:
        """Komt er een aanbieder bij, dan moet zijn betaalwijze hier ook in.

        De betaalwijze staat op de stekker; twee aanbieders mogen er één delen (Pin Vandaag
        gebruikt "ccv", besluit 26 nov 2026, PLAN_PINVANDAAG_PINTERMINAL).
        """
        order_keuzes = {code for code, _ in Order.PAYMENT_METHOD_CHOICES}
        aanbieders = {
            stekker.order_payment_method
            for sleutel, stekker in _providers().items()
            if sleutel != "mollie"
        }

        self.assertEqual(set(TERMINAL_PAYMENT_METHODS), aanbieders)
        self.assertLessEqual(set(TERMINAL_PAYMENT_METHODS), order_keuzes)

    def test_ccv_is_geen_kassa_instrument_backoffice_keuze_of_webshop_methode(self) -> None:
        for lijst in (
            COUNTER_PAYMENT_METHODS,
            BACKOFFICE_ORDER_PAYMENT_METHODS,
            VALID_PAYMENT_METHOD_CODES,
        ):
            self.assertNotIn("ccv", lijst)

    def test_backoffice_formulier_weigert_ccv_ook_in_een_handgemaakte_aanvraag(self) -> None:
        veld: Any = OrderCreateForm.base_fields["payment_method"]
        keuzes = {code for code, _ in veld.choices}

        self.assertNotIn("ccv", keuzes)
        self.assertNotIn("bitcoin", keuzes)
        self.assertIn("on_account", keuzes)
        self.assertIn("mollie", keuzes)
