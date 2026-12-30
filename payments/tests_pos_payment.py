"""Tests voor de POS-betaling-service (mollie-pinterminal COMMIT_7).

``create_pos_payment`` start een Mollie Point-of-Sale-betaling op de door het
toestel gekozen terminal. Dekt: de juiste Mollie-call (method=pointofsale +
terminalId + webhookUrl), en de fail-closed-paden — geen eigen key (geen call),
geen gekozen terminal, terminal van een andere tenant, een tweede openstaande
POS-betaling, en idempotentie op de idempotency-key. De Mollie-client is gemockt.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment
from payments.services_terminal import (
    POS_METHOD,
    PosPaymentError,
    cancel_orphan_pos_payments,
    create_pos_payment,
)

_CLIENT = "payments.services.MollieClient"
_WEBHOOK = "https://kassa.testbakkerij.nl/api/webhook/"


def _mollie_payment_mock(payment_id: str = "tr_pos_1") -> MagicMock:
    mock = MagicMock()
    mock.id = payment_id
    return mock


# Absolute (deterministische) vervaltijden; ver in toekomst = nog geldig, ver in
# verleden = zombie voorbij vervaltijd.
_FUTURE_ISO = "2099-01-01T00:00:00+00:00"
_PAST_ISO = "2000-01-01T00:00:00+00:00"


def _mollie_get_mock(
    status: str, terminal_id: str = "term_1", expires_at: str = _FUTURE_ISO
) -> MagicMock:
    """Mock voor ``client.payments.get`` bij het natrekken van een openstaande POS-betaling."""
    mock = MagicMock()
    mock.status = status
    mock.details = {"terminalId": terminal_id}
    mock.expires_at = expires_at
    return mock


class CreatePosPaymentTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant, location=self.location, mollie_terminal_id="term_1"
        )
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=self.terminal,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("12.50"),
        )

    def _call(self, **overrides: Any) -> Payment:
        kwargs: dict[str, Any] = {
            "order": self.order,
            "device": self.device,
            "webhook_url": _WEBHOOK,
            "idempotency_key": uuid4(),
        }
        kwargs.update(overrides)
        return create_pos_payment(**kwargs)

    @patch(_CLIENT)
    def test_start_roept_mollie_pointofsale_aan(self, mock_client_cls: MagicMock) -> None:
        client = MagicMock()
        client.payments.create.return_value = _mollie_payment_mock()
        mock_client_cls.return_value = client

        payment = self._call()

        self.assertEqual(payment.order, self.order)
        self.assertEqual(payment.method, POS_METHOD)
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.mollie_payment_id, "tr_pos_1")
        self.assertEqual(payment.amount, Decimal("12.50"))

        call_args = client.payments.create.call_args[0][0]
        self.assertEqual(call_args["method"], POS_METHOD)
        self.assertEqual(call_args["terminalId"], "term_1")
        self.assertEqual(call_args["webhookUrl"], _WEBHOOK)
        self.assertEqual(call_args["amount"], {"currency": "EUR", "value": "12.50"})

    @patch(_CLIENT)
    def test_geen_eigen_key_fail_closed_geen_call(self, mock_client_cls: MagicMock) -> None:
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        with self.assertRaises(ImproperlyConfigured):
            self._call()
        mock_client_cls.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    @patch(_CLIENT)
    def test_geen_gekozen_terminal_geweigerd(self, mock_client_cls: MagicMock) -> None:
        self.device.selected_terminal = None
        self.device.save(update_fields=["selected_terminal"])
        with self.assertRaises(PosPaymentError):
            self._call()
        mock_client_cls.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    @patch(_CLIENT)
    def test_terminal_andere_tenant_geweigerd(self, mock_client_cls: MagicMock) -> None:
        other_location = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere")
        ander = MollieTerminal.objects.create(
            tenant=self.other_tenant, location=other_location, mollie_terminal_id="term_ander"
        )
        self.device.selected_terminal = ander
        self.device.save(update_fields=["selected_terminal"])
        with self.assertRaises(PosPaymentError):
            self._call()
        mock_client_cls.assert_not_called()

    @patch(_CLIENT)
    def test_tweede_openstaande_pos_betaling_geweigerd(self, mock_client_cls: MagicMock) -> None:
        Payment.objects.create(
            order=self.order, amount=self.order.total, status="pending", method=POS_METHOD
        )
        with self.assertRaises(PosPaymentError):
            self._call()
        mock_client_cls.assert_not_called()

    @patch(_CLIENT)
    def test_idempotent_zelfde_key_geeft_bestaande_terug(self, mock_client_cls: MagicMock) -> None:
        key = uuid4()
        existing = Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            method=POS_METHOD,
            idempotency_key=str(key),
        )
        result = self._call(idempotency_key=key)
        self.assertEqual(result.pk, existing.pk)
        mock_client_cls.assert_not_called()

    @patch(_CLIENT)
    def test_idempotent_ook_nadat_webhook_metadata_overschreef(
        self, mock_client_cls: MagicMock
    ) -> None:
        """De sleutel overleeft de webhook, dus een retry blijft herkend.

        ``process_webhook`` vervangt het hele ``metadata``-dict, en de pin-poll
        triggert die verwerking elke twee seconden. Stond de sleutel alleen daar,
        dan viel een tweede poging door naar de per-order-grendel.
        """
        client = MagicMock()
        client.payments.create.return_value = _mollie_payment_mock()
        mock_client_cls.return_value = client
        key = uuid4()

        first = self._call(idempotency_key=key)

        # Zoals process_webhook doet: het hele metadata-veld vervangen.
        first.metadata = {"mollie_status": "open", "mollie_id": "tr_pos_1"}
        first.save(update_fields=["metadata"])

        second = self._call(idempotency_key=key)

        self.assertEqual(second.pk, first.pk)
        self.assertEqual(client.payments.create.call_count, 1)

    @patch(_CLIENT)
    def test_andere_key_op_zelfde_order_is_geen_treffer(self, mock_client_cls: MagicMock) -> None:
        Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            method=POS_METHOD,
            idempotency_key=str(uuid4()),
        )
        # Geen idempotentie-treffer, dus de per-order-grendel weigert de tweede poging.
        with self.assertRaises(PosPaymentError):
            self._call(idempotency_key=uuid4())
        mock_client_cls.assert_not_called()

    @patch(_CLIENT)
    def test_zelfde_key_bij_andere_tenant_raakt_die_betaling_niet(
        self, mock_client_cls: MagicMock
    ) -> None:
        client = MagicMock()
        client.payments.create.return_value = _mollie_payment_mock("tr_pos_eigen")
        mock_client_cls.return_value = client
        key = uuid4()
        other_location = PickupLocation.objects.create(tenant=self.other_tenant, name="Andere")
        other_order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            pickup_location=other_location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("9.00"),
        )
        vreemde = Payment.objects.create(
            order=other_order,
            amount=other_order.total,
            status="pending",
            method=POS_METHOD,
            idempotency_key=str(key),
        )

        eigen = self._call(idempotency_key=key)

        self.assertNotEqual(eigen.pk, vreemde.pk)
        self.assertEqual(eigen.order, self.order)

    @patch(_CLIENT)
    def test_mollie_fout_wordt_pos_payment_error(self, mock_client_cls: MagicMock) -> None:
        from mollie.api.error import Error as MollieError

        client = MagicMock()
        client.payments.create.side_effect = MollieError("boom")
        mock_client_cls.return_value = client
        with self.assertRaises(PosPaymentError):
            self._call()
        # De vooraf gereserveerde intentie blijft bewust herneembaar: deze generieke
        # SDK-fout bewijst niet dat Mollie niets heeft aangemaakt.
        payment = Payment.objects.get(order=self.order)
        self.assertEqual(payment.provider_creation_status, "ambiguous")
        self.assertIsNone(payment.mollie_payment_id)

    @patch(_CLIENT)
    def test_deelbedrag_int_alleen_het_saldo_niet_het_totaal(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Een afhaal-bijbetaling rekent het OPENSTAAND SALDO af, niet ``order.total``."""
        client = MagicMock()
        client.payments.create.return_value = _mollie_payment_mock()
        mock_client_cls.return_value = client

        payment = self._call(amount=Decimal("3.50"))

        self.assertEqual(payment.amount, Decimal("3.50"))
        call_args = client.payments.create.call_args[0][0]
        self.assertEqual(call_args["amount"], {"currency": "EUR", "value": "3.50"})

    @patch(_CLIENT)
    def test_bedrag_nul_of_negatief_fail_closed_geen_call(self, mock_client_cls: MagicMock) -> None:
        """Een bedrag <= 0 start nooit een (lege) pinbetaling op de terminal."""
        for bedrag in (Decimal("0.00"), Decimal("-1.00")):
            with self.assertRaises(PosPaymentError):
                self._call(amount=bedrag)
        mock_client_cls.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    def _andere_order_met_open_pos(self, mollie_id: str) -> Order:
        """Een tweede order van dezelfde tenant met een openstaande POS-betaling."""
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-03-01",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        Payment.objects.create(
            order=order,
            amount=Decimal("5.00"),
            status="pending",
            method=POS_METHOD,
            mollie_payment_id=mollie_id,
        )
        return order

    @patch(_CLIENT)
    def test_open_pinopdracht_op_terminal_blokkeert_tweede(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Staat er al een 'open' pinopdracht op DEZELFDE terminal, dan geen tweede erbij."""
        self._andere_order_met_open_pos("tr_open_1")
        client = MagicMock()
        client.payments.get.return_value = _mollie_get_mock("open", terminal_id="term_1")
        mock_client_cls.return_value = client

        with self.assertRaises(PosPaymentError):
            self._call()

        client.payments.create.assert_not_called()
        self.assertFalse(Payment.objects.filter(order=self.order).exists())

    @patch(_CLIENT)
    def test_verlopen_pinopdracht_blokkeert_niet(self, mock_client_cls: MagicMock) -> None:
        """Een bij Mollie al verlopen pinopdracht houdt een nieuwe pin niet tegen."""
        self._andere_order_met_open_pos("tr_exp_1")
        client = MagicMock()
        client.payments.get.return_value = _mollie_get_mock("expired", terminal_id="term_1")
        client.payments.create.return_value = _mollie_payment_mock()
        mock_client_cls.return_value = client

        payment = self._call()

        self.assertEqual(payment.mollie_payment_id, "tr_pos_1")
        client.payments.create.assert_called_once()

    @patch(_CLIENT)
    def test_open_maar_voorbij_vervaltijd_blokkeert_niet(self, mock_client_cls: MagicMock) -> None:
        """Een 'open' zombie voorbij z'n vervaltijd blokkeert geen nieuwe pin (geen klem)."""
        self._andere_order_met_open_pos("tr_zombie_1")
        client = MagicMock()
        client.payments.get.return_value = _mollie_get_mock(
            "open", terminal_id="term_1", expires_at=_PAST_ISO
        )
        client.payments.create.return_value = _mollie_payment_mock()
        mock_client_cls.return_value = client

        payment = self._call()

        self.assertEqual(payment.mollie_payment_id, "tr_pos_1")
        client.payments.create.assert_called_once()

    @patch(_CLIENT)
    def test_opzijgezette_opdracht_op_terminal_blokkeert_niet(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Zette de kassier de vorige poging opzij, dan mag de terminal weer gebruikt worden."""
        andere = self._andere_order_met_open_pos("tr_opzij_1")
        Payment.objects.filter(order=andere).update(pos_set_aside_at=timezone.now())
        client = MagicMock()
        client.payments.get.return_value = _mollie_get_mock("open", terminal_id="term_1")
        client.payments.create.return_value = _mollie_payment_mock()
        mock_client_cls.return_value = client

        payment = self._call()

        self.assertEqual(payment.mollie_payment_id, "tr_pos_1")
        client.payments.create.assert_called_once()
        # De opzijgezette betaling wordt niet eens bij Mollie nagetrokken (hot path).
        client.payments.get.assert_not_called()

    @patch(_CLIENT)
    def test_opzijgezette_opdracht_op_zelfde_order_blokkeert_niet(
        self, mock_client_cls: MagicMock
    ) -> None:
        """De per-order-grendel kent geen tijdvenster; zonder deze uitzondering blijft
        een afhaalbestelling met een dode pinpoging permanent onpinbaar."""
        Payment.objects.create(
            order=self.order,
            amount=self.order.total,
            status="pending",
            method=POS_METHOD,
            mollie_payment_id="tr_opzij_zelfde_order",
            pos_set_aside_at=timezone.now(),
        )
        client = MagicMock()
        client.payments.get.return_value = _mollie_get_mock("open", terminal_id="term_1")
        client.payments.create.return_value = _mollie_payment_mock("tr_pos_nieuw")
        mock_client_cls.return_value = client

        payment = self._call()

        self.assertEqual(payment.mollie_payment_id, "tr_pos_nieuw")
        client.payments.create.assert_called_once()

    @patch(_CLIENT)
    def test_levende_opdracht_zonder_opzij_blokkeert_nog_steeds(
        self, mock_client_cls: MagicMock
    ) -> None:
        """De bescherming blijft: een levende opdracht levert de nette uitleg op."""
        self._andere_order_met_open_pos("tr_levend_1")
        client = MagicMock()
        client.payments.get.return_value = _mollie_get_mock("open", terminal_id="term_1")
        mock_client_cls.return_value = client

        with self.assertRaises(PosPaymentError):
            self._call()

        client.payments.create.assert_not_called()

    @patch(_CLIENT)
    def test_open_pinopdracht_andere_terminal_blokkeert_niet(
        self, mock_client_cls: MagicMock
    ) -> None:
        """Een open pinopdracht op een ANDERE terminal blokkeert deze terminal niet."""
        self._andere_order_met_open_pos("tr_open_2")
        client = MagicMock()
        client.payments.get.return_value = _mollie_get_mock("open", terminal_id="term_anders")
        client.payments.create.return_value = _mollie_payment_mock()
        mock_client_cls.return_value = client

        payment = self._call()

        self.assertEqual(payment.mollie_payment_id, "tr_pos_1")
        client.payments.create.assert_called_once()


class CancelOrphanPosPaymentsTests(MadeFlowTestCase):
    """cancel_orphan_pos_payments ruimt pending POS-Payments lokaal op (C1)."""

    def _order(self) -> Order:
        return Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="ready_pickup",
            payment_method="cod",
            fulfilment_type="pickup",
            order_date=timezone.now(),
            total=Decimal("6.00"),
        )

    def test_pending_pos_wordt_lokaal_cancelled(self) -> None:
        order = self._order()
        pos = Payment.objects.create(
            order=order, method=POS_METHOD, amount=Decimal("6.00"), status="pending"
        )

        count = cancel_orphan_pos_payments(order)

        self.assertEqual(count, 1)
        pos.refresh_from_db()
        self.assertEqual(pos.status, "cancelled")

    def test_paid_pos_wordt_niet_geraakt(self) -> None:
        """Misbruik: een betaalde POS-Payment mag NOOIT op cancelled gezet worden."""
        order = self._order()
        pos = Payment.objects.create(
            order=order,
            method=POS_METHOD,
            amount=Decimal("6.00"),
            status="paid",
            paid_at=timezone.now(),
        )

        count = cancel_orphan_pos_payments(order)

        self.assertEqual(count, 0)
        pos.refresh_from_db()
        self.assertEqual(pos.status, "paid")

    def test_geen_pos_payment_is_noop(self) -> None:
        order = self._order()
        self.assertEqual(cancel_orphan_pos_payments(order), 0)
