"""Tests voor de kassa-pin-flow-service (mollie-pinterminal COMMIT_8).

``start_pin_sale`` bouwt de counter-order + activeert de gekozen terminal,
``cancel_pin_sale`` stopt de terminal + annuleert de order. Dekt: de juiste
POS-call, de geen-terminal-fout (zonder wees-order), idempotentie, en de cancel
(Mollie-stop + order->cancelled, fail-closed bij al-betaald). De Mollie-client is
gemockt (``payments.services.MollieClient``). De gedeelde fixtures/helpers wonen
hier; de view-tests (``tests_pin_terminal``) hergebruiken ze.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch
from uuid import uuid4

from core.test_base import TwoTenantTestCase
from kassa.models import KassaTrustedDevice
from kassa.services.pin_sale import PinSaleError, cancel_pin_sale, start_pin_sale
from orders.models import Order
from orders.models.location import PickupLocation
from payments.models import MollieTerminal
from payments.services_terminal import POS_METHOD
from products.models import Product, ProductPrice

_CLIENT = "payments.services.MollieClient"
_MOLLIE_ID = "tr_pos_view_1"
_WEBHOOK = "https://kassa.testbakkerij.nl/api/payments/webhook/"


def _mollie_create_mock(payment_id: str = _MOLLIE_ID) -> MagicMock:
    m = MagicMock()
    m.id = payment_id
    return m


def _mollie_get_mock(status: str = "open", *, is_cancelable: bool = True) -> MagicMock:
    """Mock van ``client.payments.get`` voor de cancel-flow (status + is_cancelable)."""
    m = MagicMock()
    m.status = status
    m.is_cancelable = is_cancelable
    return m


def _client_with_create(mock_cls: MagicMock) -> MagicMock:
    """Maak een Mollie-client-mock waarvan ``payments.create`` een payment teruggeeft."""
    client = MagicMock()
    client.payments.create.return_value = _mollie_create_mock()
    mock_cls.return_value = client
    return client


class _PinFixtureMixin:
    """Gedeelde fixtures: eigen Mollie-key, locatie, terminal, product + prijs."""

    def _setup_pin_fixtures(self) -> None:
        # tenant/vat_laag/price_category komen van TwoTenantTestCase (mixin-combinatie).
        tenant = self.tenant  # type: ignore[attr-defined]
        tenant.mollie_api_key = "test_mock_key"
        tenant.save(update_fields=["mollie_api_key"])
        self.location = PickupLocation.objects.create(tenant=tenant, name="Winkel")
        self.terminal = MollieTerminal.objects.create(
            tenant=tenant, location=self.location, mollie_terminal_id="term_1"
        )
        self.product = Product.objects.create(
            tenant=tenant,
            name="Brood",
            is_active=True,
            vat_category=self.vat_laag,  # type: ignore[attr-defined]
        )
        ProductPrice.objects.create(
            product=self.product,
            category=self.price_category,  # type: ignore[attr-defined]
            price=Decimal("3.00"),
        )

    def _lines(self, qty: int = 2) -> list[dict[str, Any]]:
        return [{"product_id": self.product.pk, "quantity": qty}]


class PinSaleServiceTests(_PinFixtureMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self._setup_pin_fixtures()
        self.device = KassaTrustedDevice.objects.create(
            tenant=self.tenant,
            user=self.user,
            device_token_hash="hash",
            selected_terminal=self.terminal,
        )

    def _start(self, mock_cls: MagicMock, **overrides: Any) -> Any:
        _client_with_create(mock_cls)
        kwargs: dict[str, Any] = {
            "tenant": self.tenant,
            "device": self.device,
            "lines": self._lines(2),
            "idempotency_key": uuid4(),
            "webhook_url": _WEBHOOK,
        }
        kwargs.update(overrides)
        return start_pin_sale(**kwargs)

    @patch(_CLIENT)
    def test_start_bouwt_counter_order_en_roept_pos_aan(self, mock_cls: MagicMock) -> None:
        client = _client_with_create(mock_cls)
        result = start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(2),
            idempotency_key=uuid4(),
            webhook_url=_WEBHOOK,
        )
        self.assertTrue(result.created)
        self.assertEqual(result.order.fulfilment_type, "counter")
        self.assertEqual(result.order.payment_method, "mollie")
        self.assertNotEqual(result.order.status, "completed")  # webhook zet pas betaald
        self.assertEqual(result.payment.method, POS_METHOD)
        self.assertEqual(result.payment.mollie_payment_id, _MOLLIE_ID)

        call = client.payments.create.call_args[0][0]
        self.assertEqual(call["method"], POS_METHOD)
        self.assertEqual(call["terminalId"], "term_1")
        self.assertEqual(call["webhookUrl"], _WEBHOOK)

    @patch(_CLIENT)
    def test_start_zonder_gekozen_terminal_nette_fout_geen_order(self, mock_cls: MagicMock) -> None:
        self.device.selected_terminal = None
        self.device.save(update_fields=["selected_terminal"])
        with self.assertRaises(PinSaleError):
            start_pin_sale(
                tenant=self.tenant,
                device=self.device,
                lines=self._lines(),
                idempotency_key=uuid4(),
                webhook_url=_WEBHOOK,
            )
        mock_cls.assert_not_called()  # geen Mollie-call
        self.assertFalse(
            Order.objects.filter(tenant=self.tenant, fulfilment_type="counter").exists()
        )  # geen wees-order

    @patch(_CLIENT)
    def test_start_idempotent_zelfde_key_geen_tweede_order_of_call(
        self, mock_cls: MagicMock
    ) -> None:
        client = _client_with_create(mock_cls)
        key = uuid4()
        first = start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(1),
            idempotency_key=key,
            webhook_url=_WEBHOOK,
        )
        second = start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(1),
            idempotency_key=key,
            webhook_url=_WEBHOOK,
        )
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.order.pk, second.order.pk)
        self.assertEqual(client.payments.create.call_count, 1)

    @patch(_CLIENT)
    def test_cancel_stopt_terminal_en_annuleert_order(self, mock_cls: MagicMock) -> None:
        client = _client_with_create(mock_cls)
        client.payments.get.return_value = _mollie_get_mock("open", is_cancelable=True)
        result = start_pin_sale(
            tenant=self.tenant,
            device=self.device,
            lines=self._lines(1),
            idempotency_key=uuid4(),
            webhook_url=_WEBHOOK,
        )
        cancel_pin_sale(tenant=self.tenant, order_id=result.order.pk)

        client.payments.delete.assert_called_once_with(_MOLLIE_ID)  # terminal gestopt
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, "cancelled")
        result.payment.refresh_from_db()
        self.assertEqual(result.payment.status, "cancelled")

    @patch(_CLIENT)
    def test_cancel_al_betaalde_order_geweigerd(self, mock_cls: MagicMock) -> None:
        result = self._start(mock_cls)
        result.payment.status = "paid"
        result.payment.save(update_fields=["status", "updated_at"])
        with self.assertRaises(PinSaleError):
            cancel_pin_sale(tenant=self.tenant, order_id=result.order.pk)

    @patch(_CLIENT)
    def test_cancel_niet_annuleerbaar_zet_de_poging_opzij(self, mock_cls: MagicMock) -> None:
        """Mollie weigert het intrekken (bij pointofsale altijd): opzij zetten en door.

        Vroeger strandde dit pad op "breek af op het apparaat zelf", wat bij een dood
        apparaat niet uit te voeren is. De betaling blijft ``pending`` zodat de webhook
        'm alsnog kan afronden, maar blokkeert geen volgende pin meer.
        """
        result = self._start(mock_cls)
        client = mock_cls.return_value
        client.payments.get.return_value = _mollie_get_mock("open", is_cancelable=False)

        cancel_pin_sale(tenant=self.tenant, order_id=result.order.pk)

        client.payments.delete.assert_not_called()
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, "cancelled")
        result.payment.refresh_from_db()
        self.assertEqual(result.payment.status, "pending")
        self.assertIsNotNone(result.payment.pos_set_aside_at)

    @patch(_CLIENT)
    def test_cancel_bij_mollie_al_betaald_geweigerd_zonder_delete(
        self, mock_cls: MagicMock
    ) -> None:
        # Lokaal nog 'pending' (webhook nog niet binnen), maar Mollie zegt 'paid':
        # nooit annuleren, geen delete. Vangt de webhook-race.
        result = self._start(mock_cls)
        client = mock_cls.return_value
        client.payments.get.return_value = _mollie_get_mock("paid", is_cancelable=False)

        with self.assertRaises(PinSaleError):
            cancel_pin_sale(tenant=self.tenant, order_id=result.order.pk)

        client.payments.delete.assert_not_called()
        result.order.refresh_from_db()
        self.assertNotEqual(result.order.status, "cancelled")

    @patch(_CLIENT)
    def test_cancel_bij_mollie_al_afgesloten_beweegt_lokaal_mee(self, mock_cls: MagicMock) -> None:
        # Mollie sloot de betaling zelf al af (expired): terminal is vrij, lokaal
        # meebewegen + order op cancelled, zonder delete-call.
        result = self._start(mock_cls)
        client = mock_cls.return_value
        client.payments.get.return_value = _mollie_get_mock("expired", is_cancelable=False)

        cancel_pin_sale(tenant=self.tenant, order_id=result.order.pk)

        client.payments.delete.assert_not_called()
        result.order.refresh_from_db()
        self.assertEqual(result.order.status, "cancelled")
        result.payment.refresh_from_db()
        self.assertEqual(result.payment.status, "cancelled")

    @patch(_CLIENT)
    def test_cancel_race_delete_422_zet_de_poging_opzij(self, mock_cls: MagicMock) -> None:
        # Annuleerbaar bij het lezen, maar de delete 422't alsnog (race): opzij zetten
        # i.p.v. de kassier laten stranden.
        from mollie.api.error import UnprocessableEntityError

        result = self._start(mock_cls)
        client = mock_cls.return_value
        client.payments.get.return_value = _mollie_get_mock("open", is_cancelable=True)
        client.payments.delete.side_effect = UnprocessableEntityError(  # type: ignore[no-untyped-call]
            {"status": 422, "detail": "The payment cannot be cancelled"}
        )

        cancel_pin_sale(tenant=self.tenant, order_id=result.order.pk)

        result.order.refresh_from_db()
        self.assertEqual(result.order.status, "cancelled")
        result.payment.refresh_from_db()
        self.assertEqual(result.payment.status, "pending")
        self.assertIsNotNone(result.payment.pos_set_aside_at)
