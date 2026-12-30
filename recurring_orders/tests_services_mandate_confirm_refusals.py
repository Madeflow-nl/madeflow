"""Weigeringen bij het bevestigen (PLAN_HERHALING_INCASSO COMMIT_5).

Elke weigering laat niets half achter: geen bestelling, geen betaling, geen
machtiging. Dat is het verschil tussen "de klant probeert het straks opnieuw" en
"er staat een machtiging waar niemand meer bij kan".

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from mollie.api.error import Error as MollieError

from orders.models import Order
from payments.models import DirectDebitMandate
from products.models import ProductPrice
from recurring_orders.services.mandate_confirm import (
    RESULT_ALREADY_CONFIRMED,
    RESULT_ERROR,
    RESULT_NO_DATE,
    RESULT_WITHDRAWN,
    RESULT_ZERO_AMOUNT,
    confirm_mandate_request,
)
from recurring_orders.tests_services_mandate_confirm import (
    _ENSURE_CUSTOMER,
    _PAYMENT_SERVICE,
    MandateConfirmTestBase,
)


class ConfirmMandateRefusalTests(MandateConfirmTestBase):
    """Wat er niet gebeurt als het niet kan."""

    def test_al_bevestigde_machtiging_doet_niets(self) -> None:
        self.mandate.status = DirectDebitMandate.STATUS_VALID
        self.mandate.save(update_fields=["status"])
        with patch(_PAYMENT_SERVICE) as mock_service:
            result = confirm_mandate_request(self.mandate)
        self.assertEqual(result.status, RESULT_ALREADY_CONFIRMED)
        mock_service.assert_not_called()
        self.assertEqual(Order.objects.filter(payment_method="mollie").count(), 0)

    def test_ingetrokken_aanvraag_maakt_niets_aan(self) -> None:
        """De oude mail-link mag geen bestelling en geen betaling opleveren.

        Zonder deze weigering wekt een link uit een mail van vorige week een
        gestopte vaste bestelling alsnog tot leven, inclusief afschrijving.
        """
        from recurring_orders.models import ScheduleOrderLink

        self.schedule.awaiting_confirmation = False
        self.schedule.save(update_fields=["awaiting_confirmation"])

        with patch(_PAYMENT_SERVICE) as mock_service:
            result = confirm_mandate_request(self.mandate)

        self.assertEqual(result.status, RESULT_WITHDRAWN)
        mock_service.assert_not_called()
        self.assertEqual(Order.objects.filter(payment_method="mollie").count(), 0)
        self.assertEqual(ScheduleOrderLink.objects.filter(schedule=self.schedule).count(), 0)
        self.mandate.refresh_from_db()
        self.assertIsNone(self.mandate.first_payment)

    def test_mollie_fout_laat_de_bestelling_staan(self) -> None:
        with patch(_PAYMENT_SERVICE) as mock_service:
            service = self._mock_payment_service(mock_service)
            service.create_payment.side_effect = MollieError("Mollie down")
            with patch(_ENSURE_CUSTOMER, return_value="cst_test"):
                result = confirm_mandate_request(self.mandate)

        self.assertEqual(result.status, RESULT_ERROR)
        self.assertIsNotNone(result.order)
        self.mandate.refresh_from_db()
        self.assertIsNone(self.mandate.first_payment)

    def test_bedrag_van_nul_weigert_zonder_bestelling(self) -> None:
        """Geen betaling betekent geen machtiging; dan liever niets aanmaken."""
        ProductPrice.objects.filter(product=self.product).update(price=Decimal("0.00"))
        with patch(_PAYMENT_SERVICE) as mock_service:
            result = confirm_mandate_request(self.mandate)

        self.assertEqual(result.status, RESULT_ZERO_AMOUNT)
        mock_service.assert_not_called()
        self.assertEqual(Order.objects.filter(payment_method="mollie").count(), 0)

    def test_herhaling_zonder_haalbare_dag_weigert(self) -> None:
        with (
            patch(
                "recurring_orders.services.mandate_confirm.first_confirmable_run_date",
                return_value=None,
            ),
            patch(_PAYMENT_SERVICE) as mock_service,
        ):
            result = confirm_mandate_request(self.mandate)

        self.assertEqual(result.status, RESULT_NO_DATE)
        mock_service.assert_not_called()
