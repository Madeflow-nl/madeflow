"""Het logboek van een hele pinronde, via de echte ingangen (ADR-0020, regel 5).

Elke ronde moet precies de verwachte reeks regels opleveren, zonder één onverwachte
overgang. Zo is bewezen dat elke plek die een pinstatus schrijft door de ene deur gaat.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.management import call_command
from django.utils import timezone
from mollie.api.error import BadRequestError, RequestError

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.pin_sale import cancel_pin_sale, start_pin_sale
from kassa.tests_services_pin_sale import _CLIENT, _MOLLIE_ID, _WEBHOOK, _PinFixtureMixin
from payments.models import Payment, PinAttemptEvent
from payments.services import PaymentService
from payments.services_terminal import (
    PosPaymentError,
    cancel_orphan_pos_payments,
    close_expired_pos_payment,
)
from payments.services_terminal_intent import adopt_lost_pos_response
from payments.terminal_providers import refresh_pos_payment
from payments.tests_pos_payment_idempotency import PosIdempotencyFixture

_VERLOPEN = "2000-01-01T00:00:00+00:00"


def _mollie(status: str = "open", **extra: Any) -> SimpleNamespace:
    velden: dict[str, Any] = {
        "id": _MOLLIE_ID,
        "status": status,
        "expires_at": None,
        "method": "pointofsale",
        "paid_at": None,
        "is_cancelable": False,
        "metadata": {},
    }
    velden.update(extra)
    return SimpleNamespace(**velden)


def _reeks(payment: Payment) -> list[tuple[str, str, str, str]]:
    """(soort, van, naar, bron) per regel, in volgorde."""
    regels = PinAttemptEvent.objects.filter(payment_id=payment.pk)
    return [(r.kind, r.from_state, r.to_state, r.source) for r in regels]


_GERESERVEERD = ("transition", "", "reserved", "start")
_OP_TERMINAL = ("transition", "reserved", "on_terminal", "start")


class PinrondeLogboekTests(_PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=self.terminal,
        )
        self.mollie = MagicMock()
        self.mollie.payments.create.return_value = _mollie()
        patcher = patch(_CLIENT, return_value=self.mollie)
        patcher.start()
        self.addCleanup(patcher.stop)
        result = start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(1),
            idempotency_key=uuid4(),
            webhook_url=_WEBHOOK,
        )
        self.order, self.payment = result.order, result.payment

    def tearDown(self) -> None:
        self.assertFalse(
            PinAttemptEvent.objects.filter(unexpected=True).exists(),
            "Er is een overgang vastgelegd die niet in de tabel staat.",
        )
        super().tearDown()

    def test_start_legt_reserveren_en_aankomst_op_de_terminal_vast(self) -> None:
        self.assertEqual(_reeks(self.payment), [_GERESERVEERD, _OP_TERMINAL])
        regel = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).last()
        assert regel is not None
        self.assertEqual((regel.provider, regel.provider_reference), ("mollie", _MOLLIE_ID))
        self.assertEqual(regel.tenant_id, self.tenant.pk)

    def test_poll_zonder_verandering_schrijft_niets(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open")

        refresh_pos_payment(self.tenant, self.payment)
        refresh_pos_payment(self.tenant, self.payment)

        self.assertEqual(_reeks(self.payment), [_GERESERVEERD, _OP_TERMINAL])

    def test_start_en_betaald_via_de_poll(self) -> None:
        self.mollie.payments.get.return_value = _mollie("paid")

        refresh_pos_payment(self.tenant, self.payment)

        self.assertEqual(
            _reeks(self.payment),
            [_GERESERVEERD, _OP_TERMINAL, ("transition", "on_terminal", "paid", "poll")],
        )
        regel = PinAttemptEvent.objects.filter(payment_id=self.payment.pk).last()
        assert regel is not None
        self.assertEqual(regel.verdict, "paid")
        self.assertEqual(regel.detail, {"provider_status": "paid"})

    def test_afbreken_gaat_opzij_en_het_geld_landt_alsnog_via_de_webhook(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open", is_cancelable=False)
        cancel_pin_sale(tenant=self.tenant, order_id=self.order.pk)
        self.mollie.payments.get.return_value = _mollie("paid")

        PaymentService(tenant=self.tenant).process_webhook(_MOLLIE_ID)

        self.assertEqual(
            _reeks(self.payment),
            [
                _GERESERVEERD,
                _OP_TERMINAL,
                ("stop_refused", "on_terminal", "", "stop"),
                ("set_aside", "on_terminal", "", "cashier"),
                ("transition", "on_terminal", "paid", "webhook"),
            ],
        )

    def test_geweigerd_intrekken_legt_vast_wat_de_aanbieder_zei(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open", is_cancelable=False)

        cancel_pin_sale(tenant=self.tenant, order_id=self.order.pk)

        regel = PinAttemptEvent.objects.get(payment_id=self.payment.pk, kind="stop_refused")
        self.assertEqual(regel.verdict, "open")

    def test_opruimtaak_staat_als_opruimtaak_in_het_logboek_niet_als_webhook(self) -> None:
        """Komt de webhook niet en haalt de cron de betaling op, dan moet dat te zien zijn."""
        Payment.objects.filter(pk=self.payment.pk).update(
            created_at=timezone.now() - timedelta(hours=2)
        )
        self.mollie.payments.get.return_value = _mollie("paid")

        call_command("check_pending_payments", stdout=StringIO())

        self.assertEqual(
            _reeks(self.payment),
            [_GERESERVEERD, _OP_TERMINAL, ("transition", "on_terminal", "paid", "cleanup")],
        )

    def test_bewezen_intrekking_bij_het_stoppen(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open", is_cancelable=True)

        cancel_pin_sale(tenant=self.tenant, order_id=self.order.pk)

        self.assertEqual(
            _reeks(self.payment),
            [_GERESERVEERD, _OP_TERMINAL, ("transition", "on_terminal", "cancelled", "stop")],
        )

    def test_order_anders_afgehandeld_ruimt_de_lopende_pin_op(self) -> None:
        self.assertEqual(cancel_orphan_pos_payments(self.order), 1)

        self.assertEqual(
            _reeks(self.payment),
            [_GERESERVEERD, _OP_TERMINAL, ("transition", "on_terminal", "cancelled", "cleanup")],
        )

    def test_opruimen_laat_een_intussen_betaalde_betaling_staan(self) -> None:
        verouderd = Payment.objects.get(pk=self.payment.pk)
        Payment.objects.filter(pk=self.payment.pk).update(status="paid")
        service = PaymentService(tenant=self.tenant)
        self.mollie.payments.get.return_value = _mollie("open", expires_at=_VERLOPEN)

        self.assertFalse(close_expired_pos_payment(service, verouderd))

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")
        self.assertEqual(_reeks(self.payment), [_GERESERVEERD, _OP_TERMINAL])

    def test_verlopen_opdracht_wordt_afgesloten_door_het_opruimpad(self) -> None:
        service = PaymentService(tenant=self.tenant)
        self.mollie.payments.get.return_value = _mollie("open", expires_at=_VERLOPEN)

        self.assertTrue(close_expired_pos_payment(service, self.payment))

        self.assertEqual(
            _reeks(self.payment),
            [_GERESERVEERD, _OP_TERMINAL, ("transition", "on_terminal", "expired", "cleanup")],
        )


class PinstartLogboekTests(FrozenTimeMixin, PosIdempotencyFixture):
    """De onzekere en afgewezen starts, op de fixture van de intentietests."""

    def tearDown(self) -> None:
        self.assertFalse(PinAttemptEvent.objects.filter(unexpected=True).exists())
        super().tearDown()

    def test_onzekere_start_en_replay_met_dezelfde_sleutel(self) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.side_effect = [RequestError("response kwijt"), _mollie()]

        with patch(_CLIENT, return_value=client):
            with self.assertRaises(PosPaymentError):
                self._call(key)
            payment = self._call(key)

        self.assertEqual(
            _reeks(payment),
            [
                _GERESERVEERD,
                ("transition", "reserved", "uncertain_sent", "start"),
                ("transition", "uncertain_sent", "on_terminal", "start"),
            ],
        )

    def test_definitieve_afwijzing(self) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.side_effect = BadRequestError(  # type: ignore[no-untyped-call]
            {"detail": "terminal unavailable", "status": 400}
        )

        with patch(_CLIENT, return_value=client), self.assertRaises(PosPaymentError):
            self._call(key)

        payment = Payment.objects.get(idempotency_key=str(key))
        self.assertEqual(
            _reeks(payment), [_GERESERVEERD, ("transition", "reserved", "failed", "start")]
        )

    def test_late_webhook_na_een_afwijzing_brengt_de_poging_terug(self) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.side_effect = BadRequestError(  # type: ignore[no-untyped-call]
            {"detail": "terminal unavailable", "status": 400}
        )
        with patch(_CLIENT, return_value=client), self.assertRaises(PosPaymentError):
            self._call(key)
        payment = Payment.objects.get(idempotency_key=str(key))

        adopt_lost_pos_response(
            self.tenant,
            _mollie(metadata={"payment_intent_id": payment.pk, "payment_intent_key": str(key)}),
        )

        self.assertEqual(
            _reeks(payment),
            [
                _GERESERVEERD,
                ("transition", "reserved", "failed", "start"),
                ("transition", "failed", "on_terminal", "webhook"),
            ],
        )
