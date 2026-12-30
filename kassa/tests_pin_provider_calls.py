"""IJkpunt: wat de kassa bij statuspoll, stoppen en tafel afbreken naar Mollie stuurt.

Hoort bij ``payments/tests_pos_provider_calls.py`` (ADR-0020, NAAD_1b). Geschreven en groen op
de code van vóór de stekkerdoos; legt per scenario de volledige reeks aanroepen naar Mollie
vast en wijzigt daarna niet meer. Een verschil betekent dat Mollie iets anders te zien krijgt
dan vandaag, of dat een patch stil misloopt.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, call, patch
from uuid import uuid4

from django.contrib.auth.models import User
from django.test import Client, override_settings
from mollie.api.error import RequestError, UnprocessableEntityError

from core.middleware import TenantRoutingMiddleware
from core.models import TenantStaff
from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.device_trust import DEVICE_TOKEN_COOKIE, hash_device_token
from kassa.services.pin_sale import PinSaleError, cancel_pin_sale, start_pin_sale
from kassa.services.tafel_betalen import cancel_pin_for_table
from kassa.services.tafelplan import TableError
from kassa.tests_services_pin_sale import _CLIENT, _MOLLIE_ID, _WEBHOOK, _PinFixtureMixin
from kassa.tests_services_tafel_betalen import _TafelBetalenBase
from orders.models import Order
from payments.models import Payment


def _mollie(status: str = "open", **extra: Any) -> SimpleNamespace:
    """Antwoord van Mollie als kaal object: attribuut-toegang laat geen sporen na in de mock."""
    velden: dict[str, Any] = {
        "id": _MOLLIE_ID,
        "status": status,
        "expires_at": None,
        "method": "pointofsale",
        "paid_at": None,
        "is_cancelable": False,
    }
    velden.update(extra)
    return SimpleNamespace(**velden)


def _create_call(order: Order, payment: Payment, webhook_url: str) -> Any:
    key = str(payment.idempotency_key)
    return call.create(
        {
            "amount": {"currency": "EUR", "value": f"{payment.amount:.2f}"},
            "method": "pointofsale",
            "terminalId": "term_1",
            "description": f"Bestelling {order.order_number}",
            "webhookUrl": webhook_url,
            "metadata": {
                "order_number": order.order_number,
                "idempotency_key": key,
                "payment_intent_id": payment.pk,
                "payment_intent_key": key,
            },
        },
        idempotency_key=key,
    )


class PinStoppenProviderCallsTests(_PinFixtureMixin, TwoTenantTestCase):
    """``cancel_pin_sale``: eerst lezen, alleen intrekken wat annuleerbaar is."""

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
        self.result = start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(1),
            idempotency_key=uuid4(),
            webhook_url=_WEBHOOK,
        )
        self.start = _create_call(self.result.order, self.result.payment, _WEBHOOK)

    def _stop(self) -> None:
        cancel_pin_sale(tenant=self.tenant, order_id=self.result.order.pk)

    def test_start_is_precies_een_create(self) -> None:
        self.assertEqual(self.mollie.payments.mock_calls, [self.start])

    def test_betaald_of_geautoriseerd_wordt_gelezen_en_nooit_ingetrokken(self) -> None:
        for status in ("paid", "authorized"):
            with self.subTest(status=status):
                self.mollie.payments.reset_mock()
                self.mollie.payments.get.return_value = _mollie(status)

                with self.assertRaises(PinSaleError):
                    self._stop()

                self.assertEqual(self.mollie.payments.mock_calls, [call.get(_MOLLIE_ID)])

    def test_al_afgesloten_bij_mollie_wordt_alleen_gelezen(self) -> None:
        for status in ("canceled", "expired", "failed"):
            with self.subTest(status=status):
                self.mollie.payments.reset_mock()
                Payment.objects.filter(pk=self.result.payment.pk).update(status="pending")
                Order.objects.filter(pk=self.result.order.pk).update(status="pending")
                self.mollie.payments.get.return_value = _mollie(status)

                self._stop()

                self.assertEqual(self.mollie.payments.mock_calls, [call.get(_MOLLIE_ID)])
                self.result.payment.refresh_from_db()
                self.assertEqual(self.result.payment.status, "cancelled")

    def test_open_en_niet_annuleerbaar_wordt_alleen_gelezen_en_gaat_opzij(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open", is_cancelable=False)

        self._stop()

        self.assertEqual(self.mollie.payments.mock_calls, [self.start, call.get(_MOLLIE_ID)])
        self.result.payment.refresh_from_db()
        self.assertEqual(self.result.payment.status, "pending")
        self.assertIsNotNone(self.result.payment.pos_set_aside_at)

    def test_open_en_annuleerbaar_wordt_gelezen_en_dan_ingetrokken(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open", is_cancelable=True)

        self._stop()

        self.assertEqual(
            self.mollie.payments.mock_calls,
            [self.start, call.get(_MOLLIE_ID), call.delete(_MOLLIE_ID)],
        )
        self.result.payment.refresh_from_db()
        self.assertEqual(self.result.payment.status, "cancelled")

    def test_intrekken_met_422_gaat_opzij_zonder_extra_aanroep(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open", is_cancelable=True)
        self.mollie.payments.delete.side_effect = UnprocessableEntityError(  # type: ignore[no-untyped-call]
            {"status": 422, "detail": "The payment cannot be cancelled"}
        )

        self._stop()

        self.assertEqual(
            self.mollie.payments.mock_calls,
            [self.start, call.get(_MOLLIE_ID), call.delete(_MOLLIE_ID)],
        )
        self.result.payment.refresh_from_db()
        self.assertEqual(self.result.payment.status, "pending")
        self.assertIsNotNone(self.result.payment.pos_set_aside_at)

    def test_leesfout_bij_mollie_bubbelt_door_en_trekt_niets_in(self) -> None:
        self.mollie.payments.get.side_effect = RequestError("Mollie onbereikbaar")

        with self.assertRaises(RequestError):
            self._stop()

        self.assertEqual(self.mollie.payments.mock_calls, [self.start, call.get(_MOLLIE_ID)])
        self.result.payment.refresh_from_db()
        self.assertEqual(self.result.payment.status, "pending")
        self.assertIsNone(self.result.payment.pos_set_aside_at)


@override_settings(ALLOWED_HOSTS=["*"])
class PinStatusPollProviderCallsTests(_PinFixtureMixin, TwoTenantTestCase):
    """``/api/pin/status/``: precies één lezing per poll zolang de pin loopt."""

    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()
        cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(user=cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER)
        raw_token = "device-token-abc"  # noqa: S105
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=cashier,
            device_token_hash=hash_device_token(raw_token),
            selected_terminal=self.terminal,
            label="Balie",
        )
        self.client = Client()
        self.client.login(username="kassa1", password="pw")  # noqa: S106
        self.client.cookies[DEVICE_TOKEN_COOKIE] = raw_token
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
        self.order = result.order
        self.start = _create_call(result.order, result.payment, _WEBHOOK)

    def _poll(self) -> str:
        resp = self.client.get(
            "/api/pin/status/", {"order_id": self.order.pk}, HTTP_HOST=self.kassa_host
        )
        self.assertEqual(resp.status_code, 200)
        return str(resp.json()["state"])

    def test_poll_op_lopende_pin_is_een_lezing_per_keer(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open")

        self.assertEqual(self._poll(), "waiting")
        self.assertEqual(self._poll(), "waiting")

        lezing = call.get(_MOLLIE_ID)
        self.assertEqual(self.mollie.payments.mock_calls, [self.start, lezing, lezing])

    def test_poll_naar_mislukt_en_daarna_geen_lezing_meer(self) -> None:
        self.mollie.payments.get.return_value = _mollie("failed")

        self.assertEqual(self._poll(), "failed")
        self.assertEqual(self._poll(), "failed")

        self.assertEqual(self.mollie.payments.mock_calls, [self.start, call.get(_MOLLIE_ID)])

    def test_poll_naar_betaald_en_daarna_geen_lezing_meer(self) -> None:
        self.mollie.payments.get.return_value = _mollie("paid")

        self.assertEqual(self._poll(), "paid")
        self.assertEqual(self._poll(), "paid")

        self.assertEqual(self.mollie.payments.mock_calls, [self.start, call.get(_MOLLIE_ID)])

    def test_leesfout_bij_poll_wordt_geslikt_en_blijft_wachten(self) -> None:
        self.mollie.payments.get.side_effect = RequestError("Mollie onbereikbaar")

        self.assertEqual(self._poll(), "waiting")

        self.assertEqual(self.mollie.payments.mock_calls, [self.start, call.get(_MOLLIE_ID)])


class TafelAfbrekenProviderCallsTests(_TafelBetalenBase):
    """``cancel_pin_for_table``: één lezing, daarna altijd opzij (tenzij al betaald)."""

    def setUp(self) -> None:
        super().setUp()
        self.order = self._open()
        self.betaling = Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            method="pointofsale",
            mollie_payment_id=_MOLLIE_ID,
            provider_creation_status="submitted",
            intent_tenant_id=self.tenant.pk,
            idempotency_key=str(uuid4()),
        )
        self.mollie = MagicMock()
        patcher = patch(_CLIENT, return_value=self.mollie)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _afbreken(self) -> None:
        cancel_pin_for_table(tenant=self.tenant, actor=self.user, table_id=self.tafel.pk)

    def test_open_en_niet_annuleerbaar_is_een_lezing_en_gaat_opzij(self) -> None:
        self.mollie.payments.get.return_value = _mollie("open", is_cancelable=False)

        self._afbreken()

        self.assertEqual(self.mollie.payments.mock_calls, [call.get(_MOLLIE_ID)])
        self.betaling.refresh_from_db()
        self.assertEqual(self.betaling.status, "pending")
        self.assertIsNotNone(self.betaling.pos_set_aside_at)

    def test_al_betaald_bij_mollie_weigert_na_een_lezing(self) -> None:
        self.mollie.payments.get.return_value = _mollie("paid")

        with self.assertRaises(TableError):
            self._afbreken()

        self.assertEqual(self.mollie.payments.mock_calls, [call.get(_MOLLIE_ID)])
        self.betaling.refresh_from_db()
        self.assertIsNone(self.betaling.pos_set_aside_at)

    def test_onbereikbare_mollie_is_een_poging_en_gaat_toch_opzij(self) -> None:
        self.mollie.payments.get.side_effect = RequestError("Mollie onbereikbaar")

        self._afbreken()

        self.assertEqual(self.mollie.payments.mock_calls, [call.get(_MOLLIE_ID)])
        self.betaling.refresh_from_db()
        self.assertIsNotNone(self.betaling.pos_set_aside_at)
