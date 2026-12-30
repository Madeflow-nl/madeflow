"""De stekkerdoos en de Mollie-stekker voor de pinterminal (ADR-0020)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call, patch

from django.core.exceptions import ImproperlyConfigured
from mollie.api.error import RequestError, UnprocessableEntityError

from core.test_base import MadeFlowTestCase
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment
from payments.pin_attempt import Verdict
from payments.terminal_provider_mollie import MollieTerminalProvider, mollie_verdict
from payments.terminal_providers import (
    PROVIDERS,
    provider_for_payment,
    provider_for_terminal,
    reference_of,
    refresh_pos_payment,
)

_CLIENT = "payments.services.MollieClient"


def _mollie(status: str, *, is_cancelable: bool = False) -> SimpleNamespace:
    return SimpleNamespace(id="tr_pos", status=status, is_cancelable=is_cancelable)


class _Fixture(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"  # noqa: S105
        self.tenant.save(update_fields=["mollie_api_key"])
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_1"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-09-10",
            status="processing",
            order_date="2026-09-01T10:00:00+00:00",
            total="12.50",
        )

    def _payment(self, mollie_id: str | None = "tr_pos") -> Payment:
        return Payment.objects.create(
            order=self.order,
            amount="12.50",
            status="pending",
            method="pointofsale",
            mollie_payment_id=mollie_id,
        )


class ResolverTests(_Fixture):
    def test_terminal_van_mollie_krijgt_de_mollie_stekker(self) -> None:
        self.assertIsInstance(provider_for_terminal(self.terminal), MollieTerminalProvider)

    def test_onbekende_aanbieder_is_een_configuratiefout_zonder_mollie_aanroep(self) -> None:
        self.terminal.provider = "onbekend"

        with patch(_CLIENT) as mock_cls:
            with self.assertRaises(ImproperlyConfigured):
                provider_for_terminal(self.terminal)

        mock_cls.assert_not_called()

    def test_betaling_met_mollie_kenmerk_hoort_bij_mollie(self) -> None:
        payment = self._payment()

        self.assertIsInstance(provider_for_payment(payment), MollieTerminalProvider)
        self.assertEqual(reference_of(payment), "tr_pos")

    def test_betaling_zonder_kenmerk_heeft_geen_stekker(self) -> None:
        for leeg in (None, ""):
            with self.subTest(kenmerk=leeg):
                payment = Payment(order=self.order, mollie_payment_id=leeg)

                self.assertIsNone(provider_for_payment(payment))
                self.assertEqual(reference_of(payment), "")

    def test_geregistreerde_aanbieder_wordt_gekozen_op_de_terminal(self) -> None:
        nep = MagicMock()
        nep.reference_field = "mollie_payment_id"
        self.terminal.provider = "nep"

        with patch.dict(PROVIDERS, {"nep": nep}):
            self.assertIs(provider_for_terminal(self.terminal), nep)

    def test_verversen_zonder_kenmerk_doet_niets(self) -> None:
        payment = Payment(order=self.order, mollie_payment_id=None)

        with patch(_CLIENT) as mock_cls:
            refresh_pos_payment(self.tenant, payment)

        mock_cls.assert_not_called()


class MollieVertalingTests(_Fixture):
    def test_elke_mollie_status_heeft_een_uitspraak(self) -> None:
        verwacht = {
            "open": Verdict.OPEN,
            "pending": Verdict.OPEN,
            "authorized": Verdict.AUTHORIZED,
            "paid": Verdict.PAID,
            "failed": Verdict.FAILED,
            "canceled": Verdict.CANCELLED,
            "expired": Verdict.EXPIRED,
        }
        for status, uitspraak in verwacht.items():
            with self.subTest(status=status):
                self.assertEqual(mollie_verdict(status), uitspraak)

    def test_onbekende_of_lege_status_telt_als_levend(self) -> None:
        for status in ("", None, "iets_nieuws", "PAID"):
            with self.subTest(status=status):
                self.assertEqual(mollie_verdict(status), Verdict.OPEN)


class MollieStekkerTests(_Fixture):
    def setUp(self) -> None:
        super().setUp()
        self.payment = self._payment()
        self.mollie = MagicMock()
        patcher = patch(_CLIENT, return_value=self.mollie)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stekker = MollieTerminalProvider()

    def _lees(self, antwoord: Any) -> Any:
        self.mollie.payments.get.return_value = antwoord
        return self.stekker.read(self.tenant, self.payment)

    def test_lezen_is_een_get_en_muteert_niets(self) -> None:
        reading = self._lees(_mollie("paid"))

        self.assertEqual(reading.verdict, Verdict.PAID)
        self.assertEqual(self.mollie.payments.mock_calls, [call.get("tr_pos")])
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "pending")

    def test_leesfout_bubbelt_door(self) -> None:
        self.mollie.payments.get.side_effect = RequestError("Mollie onbereikbaar")

        with self.assertRaises(RequestError):
            self.stekker.read(self.tenant, self.payment)

    def test_lezen_zonder_eigen_sleutel_is_een_configuratiefout(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])

        with self.assertRaises(ImproperlyConfigured):
            self.stekker.read(self.tenant, self.payment)

        self.mollie.payments.get.assert_not_called()

    def test_lezen_zonder_kenmerk_is_een_programmeerfout_zonder_aanroep(self) -> None:
        zonder = Payment(order=self.order, mollie_payment_id=None)

        with self.assertRaises(ValueError):
            self.stekker.read(self.tenant, zonder)

        self.mollie.payments.get.assert_not_called()

    def test_niet_annuleerbaar_is_onwaar_zonder_delete(self) -> None:
        reading = self._lees(_mollie("open", is_cancelable=False))

        self.assertFalse(self.stekker.cancel(self.tenant, self.payment, reading))
        self.mollie.payments.delete.assert_not_called()

    def test_annuleerbaar_en_delete_gelukt_is_waar(self) -> None:
        reading = self._lees(_mollie("open", is_cancelable=True))

        self.assertTrue(self.stekker.cancel(self.tenant, self.payment, reading))
        self.mollie.payments.delete.assert_called_once_with("tr_pos")

    def test_delete_met_422_is_onwaar(self) -> None:
        reading = self._lees(_mollie("open", is_cancelable=True))
        self.mollie.payments.delete.side_effect = UnprocessableEntityError(  # type: ignore[no-untyped-call]
            {"status": 422, "detail": "The payment cannot be cancelled"}
        )

        self.assertFalse(self.stekker.cancel(self.tenant, self.payment, reading))

    def test_andere_fout_bij_delete_bubbelt_door(self) -> None:
        reading = self._lees(_mollie("open", is_cancelable=True))
        self.mollie.payments.delete.side_effect = RequestError("Mollie onbereikbaar")

        with self.assertRaises(RequestError):
            self.stekker.cancel(self.tenant, self.payment, reading)

    def test_verversen_laat_de_status_landen_via_het_webhookpad(self) -> None:
        self.mollie.payments.get.return_value = SimpleNamespace(
            id="tr_pos", status="failed", method="pointofsale", paid_at=None
        )

        refresh_pos_payment(self.tenant, self.payment)

        self.assertEqual(self.mollie.payments.mock_calls, [call.get("tr_pos")])
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "failed")
