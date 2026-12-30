"""IJkpunt: wat de pinstart precies naar Mollie stuurt (ADR-0020, NAAD_1b).

Geschreven en groen op de code van vóór de stekkerdoos. Dit bestand legt per scenario de
volledige reeks aanroepen naar Mollie vast (methode, body, idempotentiesleutel) en wijzigt
daarna niet meer: elke volgende commit van de stekkerdoos moet het ongewijzigd groen houden.
Een verschil betekent dat Mollie iets anders te zien krijgt dan vandaag.

De kassapaden (statuspoll, stoppen, tafel afbreken) staan in ``kassa/tests_pin_provider_calls.py``.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call, patch
from uuid import UUID, uuid4

from django.core.exceptions import ImproperlyConfigured
from mollie.api.error import BadRequestError, RequestError

from core.test_base import FrozenTimeMixin
from orders.models import Order
from payments.models import Payment
from payments.services_terminal import PosPaymentError
from payments.tests_pos_payment_idempotency import _CLIENT, _WEBHOOK, PosIdempotencyFixture

# Ver in de toekomst: een open opdracht die nog geldig is (geen zombie).
_NOG_GELDIG = "2099-01-01T00:00:00+00:00"


def _mollie(provider_id: str, status: str = "open", **extra: Any) -> SimpleNamespace:
    """Antwoord van Mollie als kaal object: attribuut-toegang laat geen sporen na in de mock."""
    velden: dict[str, Any] = {"id": provider_id, "status": status, "expires_at": None}
    velden.update(extra)
    return SimpleNamespace(**velden)


class PosStartProviderCallsTests(FrozenTimeMixin, PosIdempotencyFixture):
    """De exacte Mollie-aanroepen van ``create_pos_payment``."""

    def _body(
        self, key: UUID, *, order: Order | None = None, value: str = "12.50"
    ) -> dict[str, Any]:
        order = order or self.order
        intent = Payment.objects.get(idempotency_key=str(key))
        return {
            "amount": {"currency": "EUR", "value": value},
            "method": "pointofsale",
            "terminalId": "term_idempotent",
            "description": f"Bestelling {order.order_number}",
            "webhookUrl": _WEBHOOK,
            "metadata": {
                "order_number": order.order_number,
                "idempotency_key": str(key),
                "payment_intent_id": intent.pk,
                "payment_intent_key": str(key),
            },
        }

    def _andere_order_met_open_pin(self, provider_id: str) -> Order:
        andere = self._order(self.tenant, self.customer, self.location, "POS-IDEM-2")
        Payment.objects.create(
            order=andere,
            amount=Decimal("5.00"),
            status="pending",
            method="pointofsale",
            mollie_payment_id=provider_id,
        )
        return andere

    def test_verse_start_is_precies_een_create(self) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.return_value = _mollie("tr_vers")

        with patch(_CLIENT, return_value=client):
            payment = self._call(key)

        self.assertEqual(
            client.payments.mock_calls,
            [call.create(self._body(key), idempotency_key=str(key))],
        )
        self.assertEqual(payment.mollie_payment_id, "tr_vers")

    def test_herhaalde_start_na_acceptatie_belt_mollie_niet_opnieuw(self) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.return_value = _mollie("tr_vers")

        with patch(_CLIENT, return_value=client):
            eerste = self._call(key)
            tweede = self._call(key)

        self.assertEqual(
            client.payments.mock_calls,
            [call.create(self._body(key), idempotency_key=str(key))],
        )
        self.assertEqual(eerste.pk, tweede.pk)

    def test_herhaalde_start_na_transportfout_stuurt_dezelfde_sleutel_en_body(self) -> None:
        key = uuid4()
        client = MagicMock()
        client.payments.create.side_effect = [RequestError("response kwijt"), _mollie("tr_na")]

        with patch(_CLIENT, return_value=client):
            with self.assertRaises(PosPaymentError):
                self._call(key)
            self._call(key)

        verwacht = call.create(self._body(key), idempotency_key=str(key))
        self.assertEqual(client.payments.mock_calls, [verwacht, verwacht])

    def test_nieuwe_sleutel_na_onzekere_poging_replayt_alleen_de_oude(self) -> None:
        oude_key, nieuwe_key = uuid4(), uuid4()
        client = MagicMock()
        client.payments.create.side_effect = [RequestError("response kwijt"), _mollie("tr_replay")]

        with patch(_CLIENT, return_value=client):
            with self.assertRaises(PosPaymentError):
                self._call(oude_key)
            payment = self._call(nieuwe_key)

        verwacht = call.create(self._body(oude_key), idempotency_key=str(oude_key))
        self.assertEqual(client.payments.mock_calls, [verwacht, verwacht])
        self.assertEqual(payment.mollie_payment_id, "tr_replay")
        self.assertFalse(Payment.objects.filter(idempotency_key=str(nieuwe_key)).exists())

    def test_replay_van_verlopen_opdracht_gevolgd_door_een_verse_create(self) -> None:
        oude_key, nieuwe_key = uuid4(), uuid4()
        client = MagicMock()
        client.payments.create.side_effect = [
            RequestError("response kwijt"),
            _mollie("tr_oud", "expired"),
            _mollie("tr_vers"),
        ]

        with patch(_CLIENT, return_value=client):
            with self.assertRaises(PosPaymentError):
                self._call(oude_key)
            self._call(nieuwe_key)

        oud = call.create(self._body(oude_key), idempotency_key=str(oude_key))
        self.assertEqual(
            client.payments.mock_calls,
            [oud, oud, call.create(self._body(nieuwe_key), idempotency_key=str(nieuwe_key))],
        )

    def test_definitieve_afwijzing_wordt_niet_herhaald_en_nieuwe_sleutel_start_vers(self) -> None:
        oude_key, nieuwe_key = uuid4(), uuid4()
        client = MagicMock()
        client.payments.create.side_effect = [
            BadRequestError({"detail": "terminal unavailable", "status": 400}),  # type: ignore[no-untyped-call]
            _mollie("tr_vers"),
        ]

        with patch(_CLIENT, return_value=client):
            with self.assertRaises(PosPaymentError):
                self._call(oude_key)
            self._call(nieuwe_key)

        self.assertEqual(
            client.payments.mock_calls,
            [
                call.create(self._body(oude_key), idempotency_key=str(oude_key)),
                call.create(self._body(nieuwe_key), idempotency_key=str(nieuwe_key)),
            ],
        )

    def test_open_opdracht_op_dezelfde_terminal_wordt_gelezen_en_blokkeert_de_create(self) -> None:
        self._andere_order_met_open_pin("tr_bezet")
        client = MagicMock()
        client.payments.get.return_value = _mollie(
            "tr_bezet", details={"terminalId": "term_idempotent"}, expires_at=_NOG_GELDIG
        )

        with patch(_CLIENT, return_value=client):
            with self.assertRaises(PosPaymentError):
                self._call(uuid4())

        self.assertEqual(client.payments.mock_calls, [call.get("tr_bezet")])

    def test_afgeronde_opdracht_op_de_terminal_wordt_gelezen_en_daarna_volgt_de_create(
        self,
    ) -> None:
        self._andere_order_met_open_pin("tr_klaar")
        key = uuid4()
        client = MagicMock()
        client.payments.get.return_value = _mollie(
            "tr_klaar", "paid", details={"terminalId": "term_idempotent"}
        )
        client.payments.create.return_value = _mollie("tr_vers")

        with patch(_CLIENT, return_value=client):
            self._call(key)

        self.assertEqual(
            client.payments.mock_calls,
            [call.get("tr_klaar"), call.create(self._body(key), idempotency_key=str(key))],
        )

    def test_tenant_zonder_eigen_sleutel_maakt_geen_client_aan(self) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])

        with patch(_CLIENT) as mock_cls:
            with self.assertRaises(ImproperlyConfigured):
                self._call(uuid4())

        mock_cls.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=self.order).exists())
