"""Bijbetaling: reservering vóór Mollie, en opruimen kijkt eerst bij Mollie.

BakteamROOD okt 2026 (BTR-2026-0001, Codex 0104/0105):

- Twee gelijktijdige wijzigingen konden allebei langs de pending-check, want die
  check en het opslaan liepen zonder lock en de Mollie-call zat ertussen. Nu wordt
  de wijziging onder ``select_for_update`` gereserveerd vóór Mollie wordt gebeld.
- Het opruimen na de timeout rolde terug zonder te kijken of de klant intussen
  had betaald; de betaalde bijbetaling verdween dan. Nu verwerkt het opruimen
  eerst de echte Mollie-status (zelfde pad als de webhook).
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone

from orders.models import Order
from payments.models import Payment
from payments.services_modification import (
    create_modification_payment,
    settle_expired_pending_modification,
)
from payments.tests_modification_payment import ModificationPaymentTestBase


class ReserveringVoorMollieTests(ModificationPaymentTestBase):
    @patch("payments.services.PaymentService")
    def test_wijziging_is_gereserveerd_voordat_mollie_wordt_gebeld(
        self, mock_service_class: MagicMock
    ) -> None:
        gezien: dict[str, object] = {}

        def create_payment(**kwargs: object) -> tuple[MagicMock, str]:
            # Op het moment van de Mollie-call staat de reservering al in de DB, dus
            # een tweede gelijktijdige wijziging ziet has_pending_modification.
            gezien["pending"] = Order.objects.get(pk=self.order.pk).has_pending_modification
            return MagicMock(mollie_payment_id="tr_RESERVED"), "https://mollie.test/c"

        mock_service_class.return_value.create_payment.side_effect = create_payment

        order, _url = create_modification_payment(self.order, [(self.product.id, 8)])

        self.assertTrue(gezien["pending"])
        order.refresh_from_db()
        self.assertEqual(order.pending_payment_id, "tr_RESERVED")
        # De bijbetaling is als bijbetaling gemarkeerd: hij activeert nooit een order.
        bijbetaling = mock_service_class.return_value.create_payment.call_args.kwargs["payment"]
        self.assertEqual(bijbetaling.purpose, Payment.PURPOSE_MODIFICATION)

    @patch("payments.services.PaymentService")
    def test_mollie_fout_geeft_de_reservering_weer_vrij(
        self, mock_service_class: MagicMock
    ) -> None:
        mock_service_class.return_value.create_payment.side_effect = RuntimeError("Mollie plat")

        with self.assertRaises(RuntimeError):
            create_modification_payment(self.order, [(self.product.id, 8)])

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
        self.assertIsNone(self.order.pending_modification_data)


class OpruimenKijktBijMollieTests(ModificationPaymentTestBase):
    def _verlopen_pending(self, mollie_id: str = "tr_LATE") -> None:
        self.order.pending_payment_id = mollie_id
        self.order.pending_modification_data = {
            "lines": [(self.product.id, 8)],
            "diff_amount": "10.50",
        }
        self.order.pending_modification_expires_at = timezone.now() - timedelta(minutes=5)
        self.order.save(
            update_fields=[
                "pending_payment_id",
                "pending_modification_data",
                "pending_modification_expires_at",
            ]
        )

    def _payment(self, mollie_id: str = "tr_LATE") -> Payment:
        return Payment.objects.create(
            order=self.order, mollie_payment_id=mollie_id, amount=Decimal("10.50"), status="pending"
        )

    def _mollie(self, status: str, *, cancelable: bool = False) -> MagicMock:
        """Nep-PaymentService: Mollie meldt *status*; process_webhook doet wat de echte
        webhook doet (na een annulering is de status 'canceled')."""
        service = MagicMock()
        service.client.payments.get.return_value = MagicMock(
            status=status, is_cancelable=cancelable
        )

        def process_webhook(mollie_payment_id: str) -> None:
            from payments.services_modification import handle_webhook_for_pending_modification

            nu = "canceled" if service.client.payments.delete.called else status
            nu = "cancelled" if nu == "canceled" else nu
            handle_webhook_for_pending_modification(Order.objects.get(pk=self.order.pk), nu)

        service.process_webhook.side_effect = process_webhook
        return service

    def test_na_timeout_toch_betaald_wordt_toegepast(self) -> None:
        self._verlopen_pending()
        self._payment()
        with patch("payments.services.PaymentService", return_value=self._mollie("paid")):
            settle_expired_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 8)

    def test_verlopen_bij_mollie_wordt_teruggedraaid(self) -> None:
        self._verlopen_pending()
        self._payment()
        with patch("payments.services.PaymentService", return_value=self._mollie("expired")):
            settle_expired_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
        line = self.order.lines.first()
        assert line is not None
        self.assertEqual(line.quantity, 5)

    def test_nog_open_bij_mollie_blijft_staan(self) -> None:
        self._verlopen_pending()
        self._payment()
        with patch("payments.services.PaymentService", return_value=self._mollie("open")):
            settle_expired_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertEqual(self.order.pending_payment_id, "tr_LATE")

    def test_mollie_onbereikbaar_draait_niets_terug(self) -> None:
        self._verlopen_pending()
        self._payment()
        service = MagicMock()
        service.client.payments.get.side_effect = RuntimeError("netwerk")
        with patch("payments.services.PaymentService", return_value=service):
            settle_expired_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertEqual(self.order.pending_payment_id, "tr_LATE")
        service.process_webhook.assert_not_called()

    def test_open_en_annuleerbaar_wordt_geannuleerd_en_teruggedraaid(self) -> None:
        """Een open overboeking houdt de order niet dagen op slot (koude blik 22 okt)."""
        self._verlopen_pending()
        self._payment()
        service = self._mollie("open", cancelable=True)
        with patch("payments.services.PaymentService", return_value=service):
            settle_expired_pending_modification(self.order)

        service.client.payments.delete.assert_called_once_with("tr_LATE")
        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)

    def test_niet_meer_toepasbaar_wordt_teruggedraaid_met_melding(self) -> None:
        """Betaald, maar de order is intussen afgehaald: de promote faalt. Niet eeuwig
        laten hangen: terugdraaien en de bakker een melding geven (koude blik 22 okt)."""
        from alerts.models import Alert

        self._verlopen_pending()
        self._payment()
        service = self._mollie("paid")
        service.process_webhook.side_effect = ValueError("order is al afgehaald")
        with patch("payments.services.PaymentService", return_value=service):
            settle_expired_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
        self.assertTrue(
            Alert.objects.filter(
                alert_type="modification_not_applied", related_object_id=self.order.pk
            ).exists()
        )

    def test_tijdelijke_mollie_fout_bij_verwerken_draait_niets_terug(self) -> None:
        """Koude blik ronde 2: een time-out of 5xx in process_webhook is geen 'past
        niet meer'. De wijziging blijft staan; de volgende run probeert opnieuw."""
        from mollie.api.error import Error as MollieError

        from alerts.models import Alert

        self._verlopen_pending()
        self._payment()
        service = self._mollie("paid")
        service.process_webhook.side_effect = MollieError("503 Service Unavailable")
        with patch("payments.services.PaymentService", return_value=service):
            settle_expired_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertEqual(self.order.pending_payment_id, "tr_LATE")
        self.assertFalse(Alert.objects.filter(related_object_id=self.order.pk).exists())

    def test_bakkerij_zonder_mollie_key_crasht_niet(self) -> None:
        """Koude blik ronde 2: ImproperlyConfigured bij het aanmaken van de service
        mag de uurrun niet laten crashen."""
        from django.core.exceptions import ImproperlyConfigured

        self._verlopen_pending()
        self._payment()
        with patch(
            "payments.services.PaymentService", side_effect=ImproperlyConfigured("geen key")
        ):
            settle_expired_pending_modification(self.order)

        self.order.refresh_from_db()
        self.assertEqual(self.order.pending_payment_id, "tr_LATE")

    def test_zonder_lokale_betaling_wordt_teruggedraaid(self) -> None:
        """Geen Payment met dit id (reservering van een gecrashte aanmaak): er is
        geen geld onderweg, dus terugdraaien zonder Mollie te bellen."""
        self._verlopen_pending("reservering-zonder-betaling")
        with patch("payments.services.PaymentService") as mock_service_class:
            settle_expired_pending_modification(self.order)
            mock_service_class.assert_not_called()

        self.order.refresh_from_db()
        self.assertIsNone(self.order.pending_payment_id)
