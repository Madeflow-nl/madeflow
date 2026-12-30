"""Tests voor afhaal-afrekenen via de Mollie-pinterminal (``start_pin_for_pickup``).

Het pin-zusje van de afhaal-QR-flow: zet de marker ``kassa_settle_on_payment`` en
laat dezelfde webhook (``finalize_kassa_pickup_after_payment``) de order afronden,
maar het geld loopt écht over de terminal (``pending`` POS-Payment) i.p.v. direct
als betaald geboekt (de oude ``settle_pickup``-bug die dubbele omzet veroorzaakte).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from django.utils import timezone

from core.models import ActivityLog
from core.test_base import MadeFlowTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.pickup import (
    PickupPinResult,
    PickupSettleError,
    cancel_pin_for_pickup,
    start_pin_for_pickup,
)
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal, Payment
from payments.services import PaymentService
from payments.services_terminal import POS_METHOD, PosPaymentError

_POS_ID = "tr_kassa_afhaal_pin_1"
_RECEIPT_PATH = "orders.services.receipt.enqueue_receipt"
_WEBHOOK = "https://kassa.test/api/payments/webhook/"


def _pos_create_mock() -> MagicMock:
    m = MagicMock()
    m.id = _POS_ID
    return m


def _pos_paid_mock() -> MagicMock:
    m = MagicMock()
    m.status = "paid"
    m.id = _POS_ID
    m.method = POS_METHOD
    m.paid_at = "2026-03-01T12:00:00+00:00"
    return m


class PickupPinServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.location = PickupLocation.objects.create(tenant=self.tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=self.tenant,
            location=self.location,
            mollie_terminal_id="term_1",
            label="Toonbank",
        )
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=self.terminal,
        )

    def _order(
        self,
        *,
        total: str = "6.00",
        status: str = "ready_pickup",
        payment_method: str = "cod",
        prepaid: str | None = None,
    ) -> Order:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=status,
            order_date=timezone.now(),
            pickup_date=timezone.localdate(),
            fulfilment_type="pickup",
            payment_method=payment_method,
            total=Decimal(total),
        )
        if prepaid is not None:
            Payment.objects.create(
                order=order,
                method="mollie",
                amount=Decimal(prepaid),
                status="paid",
                paid_at=timezone.now(),
            )
        return order

    def _start(self, mock_cls: MagicMock, order: Order, **kwargs: Any) -> PickupPinResult:
        client = MagicMock()
        client.payments.create.return_value = _pos_create_mock()
        client.payments.get.return_value = _pos_paid_mock()
        mock_cls.return_value = client
        return start_pin_for_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            device=self.device,
            webhook_url=_WEBHOOK,
            idempotency_key=kwargs.pop("idempotency_key", uuid4()),
            **kwargs,
        )

    @patch("payments.services.MollieClient")
    def test_start_zet_marker_en_pending_pos_betaling(self, mock_cls: MagicMock) -> None:
        order = self._order(total="6.00")
        result = self._start(mock_cls, order)
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
        self.assertNotEqual(order.status, "completed")
        pos = order.payments.get(method=POS_METHOD)
        self.assertEqual(pos.status, "pending")
        self.assertEqual(pos.amount, Decimal("6.00"))
        self.assertEqual(result.amount, Decimal("6.00"))
        self.assertEqual(result.terminal_label, "Toonbank")
        self.assertTrue(
            ActivityLog.objects.filter(
                action="kassa_pickup_pin_started", target_id=order.pk
            ).exists()
        )

    @patch("payments.services.MollieClient")
    def test_int_alleen_het_saldo_niet_het_totaal(self, mock_cls: MagicMock) -> None:
        """Vooruitbetaalde order + afhaal-upsell: de terminal krijgt alleen het saldo."""
        order = self._order(total="9.00", payment_method="mollie", prepaid="6.00")
        self.assertEqual(order.outstanding_balance, Decimal("3.00"))
        self._start(mock_cls, order)
        payload = mock_cls.return_value.payments.create.call_args[0][0]
        self.assertEqual(payload["amount"], {"currency": "EUR", "value": "3.00"})
        self.assertEqual(order.payments.get(method=POS_METHOD).amount, Decimal("3.00"))

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_webhook_rondt_af_en_wist_marker(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        order = self._order(total="6.00", status="ready_pickup")
        self._start(mock_cls, order, receipt_email="klant@example.com")
        PaymentService(tenant=self.tenant).process_webhook(_POS_ID)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.kassa_settle_on_payment)
        self.assertEqual(order.payments.get(method=POS_METHOD).status, "paid")
        mock_receipt.assert_called_once()

    @patch("payments.services.MollieClient")
    def test_geen_gekozen_terminal_wist_marker_en_faalt(self, mock_cls: MagicMock) -> None:
        """Vangnet: zonder gekozen terminal geen betaling én geen verdwaalde marker."""
        self.device.selected_terminal = None
        self.device.save(update_fields=["selected_terminal"])
        order = self._order(total="6.00")
        with self.assertRaises(PosPaymentError):
            self._start(mock_cls, order)
        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)
        self.assertFalse(order.payments.exists())

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_tweede_start_wist_marker_van_levende_betaling_niet(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        """KRS-2026-0748: een tweede pin-start terwijl de eerste betaling nog leeft mag
        de marker niet wissen; hij geeft de bestaande betaling idempotent terug en de
        eerste betaling rondt de order via de webhook alsnog op ``completed`` af."""
        order = self._order(total="6.00")
        self._start(mock_cls, order)
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
        pos = order.payments.get(method=POS_METHOD)

        # Tweede start met een NIEUWE sleutel: ``create_pos_payment`` weigert (dubbele
        # pending POS-betaling) -> de except geeft de bestaande betaling idempotent terug.
        second = self._start(mock_cls, order, idempotency_key=uuid4())

        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)  # marker OVERLEEFT de tweede start
        self.assertEqual(order.payments.filter(method=POS_METHOD).count(), 1)  # geen dubbel
        self.assertEqual(second.amount, pos.amount)
        self.assertEqual(second.terminal_label, "Toonbank")

        # De eerste betaling wordt ``paid`` -> order ``completed`` (i.p.v. teruggevallen).
        PaymentService(tenant=self.tenant).process_webhook(_POS_ID)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.kassa_settle_on_payment)

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_webhook_rondt_pos_afhaal_af_ook_met_marker_false(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        """KRS-2026-0748-vangnet: ook als de marker (fout) False staat, rondt de webhook
        een volledig via de pinterminal betaalde afhaal-order op ``completed`` af i.p.v.
        terug te vallen naar ``processing``."""
        order = self._order(total="6.00", status="ready_pickup")
        self._start(mock_cls, order)
        # Simuleer dat de marker om wat voor reden ook False is geraakt.
        order.refresh_from_db()
        order.kassa_settle_on_payment = False
        order.save(update_fields=["kassa_settle_on_payment"])

        PaymentService(tenant=self.tenant).process_webhook(_POS_ID)

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payments.get(method=POS_METHOD).status, "paid")

    @patch("payments.services.MollieClient")
    def test_cancel_pin_behoudt_order_en_wist_marker(self, mock_cls: MagicMock) -> None:
        """B3: afhaal-pin afbreken zet de poging opzij + wist de marker, maar laat de
        order op ``ready_pickup`` staan (i.t.t. counter pin_cancel, dat cancelt).

        Zonder Mollie-call: de order blijft staan, dus een betaling die tegen de
        verwachting in toch binnenkomt landt gewoon goed. Daarom werkt dit pad ook
        als de terminal of Mollie niet reageert.
        """
        order = self._order(total="6.00")
        self._start(mock_cls, order)
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
        client = mock_cls.return_value
        client.payments.get.reset_mock()

        cancel_pin_for_pickup(tenant=self.tenant, order_id=order.pk)

        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")  # order behouden, NIET geannuleerd
        self.assertFalse(order.kassa_settle_on_payment)  # marker gewist
        pos = order.payments.get(method=POS_METHOD)
        self.assertEqual(pos.status, "pending")  # webhook mag 'm alsnog afronden
        self.assertIsNotNone(pos.pos_set_aside_at)
        client.payments.get.assert_not_called()
        client.payments.delete.assert_not_called()
        self.assertTrue(
            ActivityLog.objects.filter(
                action="kassa_pickup_pin_afgebroken", target_id=order.pk
            ).exists()
        )

    @patch("payments.services.MollieClient")
    def test_cancel_pin_werkt_ook_als_de_pin_al_dood_is(self, mock_cls: MagicMock) -> None:
        """Koude blik 22 aug: dit was de enige uitweg en die mag nooit stranden.

        Een pin die op de terminal is weggedrukt of die verliep en door
        check_pending_payments is opgeruimd, staat niet meer op pending. Afbreken moet
        dan gewoon doorlopen en de settle-marker wissen; blijft die staan, dan kan een
        latere, ongerelateerde betaling de bestelling stil afronden.
        """
        order = self._order(total="6.00")
        self._start(mock_cls, order)
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
        pos = order.payments.get(method=POS_METHOD)
        pos.status = "expired"
        pos.save(update_fields=["status"])

        cancel_pin_for_pickup(tenant=self.tenant, order_id=order.pk)

        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")
        self.assertFalse(order.kassa_settle_on_payment)  # marker gewist, geen 409

    @patch("payments.services.MollieClient")
    def test_opzijgezette_pin_telt_niet_als_levende_pin_bij_nieuwe_start(
        self, mock_cls: MagicMock
    ) -> None:
        """Koude blik 22 aug: de laatste lees-plek van pos_set_aside_at die nog ontbrak.

        Mislukt een tweede pin-start terwijl er alleen een OPZIJGEZETTE poging staat,
        dan is dat geen "tweede start op een levende pin": de marker moet terug en de
        fout hoort door te komen, in plaats van de verlaten poging als lopende pin te
        presenteren.
        """
        order = self._order(total="6.00")
        self._start(mock_cls, order)
        cancel_pin_for_pickup(tenant=self.tenant, order_id=order.pk)
        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)

        # Tweede start mislukt (bv. Mollie-hik): geen levende pin, dus gewoon falen.
        client = MagicMock()
        client.payments.create.side_effect = PosPaymentError("boem")
        mock_cls.return_value = client
        with self.assertRaises(PosPaymentError):
            start_pin_for_pickup(
                tenant=self.tenant,
                order_id=order.pk,
                device=self.device,
                webhook_url=_WEBHOOK,
                idempotency_key=uuid4(),
            )

        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)  # marker teruggezet

    @patch("payments.services.MollieClient")
    def test_qr_na_afgebroken_pin_maakt_een_echte_nieuwe_betaling(
        self, mock_cls: MagicMock
    ) -> None:
        """Koude blik 22 aug, tweede ronde: "anders afrekenen" is de kernbelofte.

        Een opzijgezette pinpoging blijft bewust `pending` en heeft een Mollie-id, dus de
        idempotentie-tak van de QR-start pakte hem op als "lopende QR". Die heeft geen
        checkout_url, dus de kassier kreeg een lege QR en een scherm dat wachtte op een
        betaling die nooit bestond.
        """
        from kassa.services.pickup import start_qr_for_pickup

        order = self._order(total="6.00")
        self._start(mock_cls, order)
        cancel_pin_for_pickup(tenant=self.tenant, order_id=order.pk)

        client = MagicMock()
        qr_mock = MagicMock()
        qr_mock.id = "tr_afhaal_qr_na_pin"
        qr_mock.checkout_url = "https://checkout.mollie.test/na-pin"
        client.payments.create.return_value = qr_mock
        mock_cls.return_value = client

        result = start_qr_for_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            redirect_url="https://kassa.test/bedankt",
            webhook_url=_WEBHOOK,
        )

        self.assertTrue(result.created)
        self.assertEqual(result.checkout_url, "https://checkout.mollie.test/na-pin")
        self.assertNotEqual(result.qr_data_uri, "")

    def test_cancel_pin_geweigerd_bij_al_betaald(self) -> None:
        """Grendel: een al (via de pinterminal) betaalde afhaal-order kan niet worden
        afgebroken - het geld is binnen, de order moet afgehaald worden."""
        order = self._order(total="6.00")
        Payment.objects.create(
            order=order,
            method=POS_METHOD,
            amount=Decimal("6.00"),
            status="paid",
            paid_at=timezone.now(),
        )
        with self.assertRaises(PickupSettleError):
            cancel_pin_for_pickup(tenant=self.tenant, order_id=order.pk)

    @patch("payments.services.MollieClient")
    def test_al_betaalde_order_geweigerd(self, mock_cls: MagicMock) -> None:
        order = self._order(total="6.00", payment_method="mollie", prepaid="6.00")
        with self.assertRaises(PickupSettleError):
            self._start(mock_cls, order)

    @patch("payments.services.MollieClient")
    def test_gewijzigd_totaal_geweigerd(self, mock_cls: MagicMock) -> None:
        order = self._order(total="6.00")
        with self.assertRaises(PickupSettleError):
            self._start(mock_cls, order, expected_total=Decimal("5.00"))
