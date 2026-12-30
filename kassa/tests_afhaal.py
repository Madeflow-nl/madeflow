"""Tests voor afhaal-afrekenen (COMMIT_6): markeer afgehaald / contant-pin / QR.

Dekt de service (``kassa.services.pickup``), de webhook-afronding voor een
afhaal-QR (``finalize_kassa_pickup_after_payment``) en de view-laag (rol-gate,
tenant-isolatie, serializer-validatie).
"""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import User
from django.test import Client, override_settings
from django.utils import timezone

from core.middleware import TenantRoutingMiddleware
from core.models import ActivityLog, Tenant, TenantStaff
from core.models.audit_log import AuditLog
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from kassa.services.pickup import (
    PickupQrResult,
    PickupSettleError,
    cancel_qr_for_pickup,
    settle_pickup,
    start_qr_for_pickup,
)
from orders.models import Order, OrderStatusLog
from orders.services.daily_revenue import generate_daily_revenue
from payments.models import Payment
from payments.services import PaymentService
from payments.services_terminal import POS_METHOD
from products.models import Product, ProductPrice

_MOLLIE_ID = "tr_kassa_afhaal_1"
_RECEIPT_PATH = "orders.services.receipt.enqueue_receipt"


def _mollie_create_mock() -> MagicMock:
    m = MagicMock()
    m.id = _MOLLIE_ID
    m.checkout_url = "https://checkout.mollie.test/afhaal"
    return m


def _mollie_paid_mock() -> MagicMock:
    m = MagicMock()
    m.status = "paid"
    m.id = _MOLLIE_ID
    m.method = "ideal"
    m.paid_at = "2026-03-01T12:00:00+00:00"
    return m


def _make_pickup_order(
    tenant: Tenant,
    customer: Customer,
    *,
    total: str = "6.00",
    status: str = "ready_pickup",
    payment_method: str | None = None,
    paid: bool = False,
) -> Order:
    """Maak een afhaal-order; optioneel met een betaalde Payment (al betaald)."""
    if payment_method is None:
        # 'al betaald' afhaal = online vooraf voldaan (mollie); anders cod.
        payment_method = "mollie" if paid else "cod"
    order = Order.objects.create(
        tenant=tenant,
        customer=customer,
        status=status,
        order_date=timezone.now(),
        pickup_date=timezone.localdate(),
        fulfilment_type="pickup",
        payment_method=payment_method,
        total=Decimal(total),
    )
    if paid:
        Payment.objects.create(
            order=order,
            method="mollie",
            amount=Decimal(total),
            status="paid",
            paid_at=timezone.now(),
        )
    return order


class PickupSettleServiceTests(MadeFlowTestCase):
    """Synchrone afhandeling: markeer afgehaald + contant/pin."""

    def _order(self, **kwargs: Any) -> Order:
        return _make_pickup_order(self.tenant, self.customer, **kwargs)

    def test_mark_picked_up_paid_completes_without_new_payment(self) -> None:
        order = self._order(paid=True)
        result = settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        result.refresh_from_db()
        self.assertEqual(result.status, "completed")
        # Geen contant/pin counter-betaling aangemaakt (alleen de bestaande mollie).
        self.assertEqual(order.payments.filter(method__in=["contant", "pin"]).count(), 0)

    def test_settle_and_pickup_contant_records_payment_and_completes(self) -> None:
        order = self._order(total="6.00")
        result = settle_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            action="settle_and_pickup",
            method="contant",
        )
        result.refresh_from_db()
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.payment_method, "contant")
        self.assertEqual(order.payments.filter(method="contant", status="paid").count(), 1)
        # Observability COMMIT_8b: afhaal-afrekenen schrijft een audit-regel.
        self.assertTrue(
            AuditLog.objects.filter(action="kassa_pickup_settle", target_id=order.pk).exists()
        )

    def test_settle_contant_ruimt_verweesde_pin_op(self) -> None:
        """C1: rekent de kassier toch contant af terwijl er nog een pin openstond, dan
        wordt de verweesde pending POS-Payment lokaal opgeruimd (geen wees)."""
        order = self._order(total="6.00")
        pos = Payment.objects.create(
            order=order,
            method=POS_METHOD,
            amount=Decimal("6.00"),
            status="pending",
            mollie_payment_id="tr_orphan",
        )
        settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="contant"
        )
        pos.refresh_from_db()
        self.assertEqual(pos.status, "cancelled")
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payments.filter(method="contant", status="paid").count(), 1)

    def test_settle_and_pickup_pin(self) -> None:
        order = self._order()
        result = settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="pin"
        )
        self.assertEqual(result.payment_method, "pin")
        self.assertEqual(result.status, "completed")

    def test_idempotent_double_settle(self) -> None:
        order = self._order()
        settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="contant"
        )
        # Tweede klik: al completed -> no-op, geen tweede betaling/transitie.
        again = settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="contant"
        )
        self.assertEqual(again.status, "completed")
        self.assertEqual(order.payments.filter(method="contant", status="paid").count(), 1)

    def test_settle_total_mismatch_refused(self) -> None:
        order = self._order(total="6.00")
        with self.assertRaises(PickupSettleError):
            settle_pickup(
                tenant=self.tenant,
                order_id=order.pk,
                action="settle_and_pickup",
                method="contant",
                expected_total=Decimal("5.00"),
            )
        order.refresh_from_db()
        self.assertNotEqual(order.status, "completed")
        self.assertEqual(order.payments.filter(method="contant").count(), 0)

    def test_settle_total_match_ok(self) -> None:
        order = self._order(total="6.00")
        result = settle_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            action="settle_and_pickup",
            method="pin",
            expected_total=Decimal("6.00"),
        )
        result.refresh_from_db()
        self.assertEqual(result.status, "completed")

    def test_mark_picked_up_unpaid_refused(self) -> None:
        order = self._order(paid=False)
        with self.assertRaises(PickupSettleError):
            settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        order.refresh_from_db()
        self.assertNotEqual(order.status, "completed")

    def test_mark_picked_up_on_account_completes_no_payment(self) -> None:
        # Een op-rekening-afhaalorder mag afgegeven worden zonder te innen:
        # completed, geen counter-betaling, payment_method blijft on_account.
        order = self._order(payment_method="on_account", total="6.00")
        self.assertGreater(order.outstanding_balance, 0)  # saldo staat open (factuur)
        result = settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        result.refresh_from_db()
        self.assertEqual(result.status, "completed")
        self.assertEqual(result.payment_method, "on_account")
        self.assertEqual(order.payments.filter(method__in=["contant", "pin"]).count(), 0)
        # Audit-pariteit: de afgifte staat in de status-historie (zoals een gewone afhaling).
        self.assertTrue(
            OrderStatusLog.objects.filter(order=order, new_status="completed", via="kassa").exists()
        )

    def test_mark_picked_up_cod_with_balance_refused(self) -> None:
        # Kroontest: alleen on_account is de uitzondering. Een cod-order met een
        # openstaand saldo MOET aan de balie afgerekend worden (anti-footgun).
        order = self._order(payment_method="cod", total="6.00")
        with self.assertRaises(PickupSettleError):
            settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        order.refresh_from_db()
        self.assertNotEqual(order.status, "completed")

    def test_mark_picked_up_on_account_idempotent(self) -> None:
        order = self._order(payment_method="on_account", total="6.00")
        settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        again = settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        self.assertEqual(again.status, "completed")
        # Geen tweede transitie: precies een completed-log.
        self.assertEqual(
            OrderStatusLog.objects.filter(order=order, new_status="completed").count(), 1
        )

    def test_on_account_completed_not_booked_in_daily_revenue(self) -> None:
        # Geld-veiligheid: een afgegeven on_account-order komt NIET in de dagomzet
        # (die boekt alleen mollie/cod/contant/pin); de betaling loopt via de factuur.
        order = self._order(payment_method="on_account", total="6.00")
        settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        generate_daily_revenue(self.tenant, timezone.localdate())
        order.refresh_from_db()
        self.assertIsNone(order.daily_revenue_id)

    def test_invalid_method_refused(self) -> None:
        order = self._order()
        with self.assertRaises(PickupSettleError):
            settle_pickup(
                tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="bitcoin"
            )

    def test_unknown_action_refused(self) -> None:
        order = self._order()
        with self.assertRaises(PickupSettleError):
            settle_pickup(tenant=self.tenant, order_id=order.pk, action="teleport")

    @patch(_RECEIPT_PATH, return_value=True)
    def test_receipt_sent_when_email_given(self, mock_send: MagicMock) -> None:
        order = self._order()
        settle_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            action="settle_and_pickup",
            method="contant",
            receipt_email="klant@example.com",
        )
        mock_send.assert_called_once()

    @patch(_RECEIPT_PATH, return_value=True)
    def test_no_receipt_when_email_blank(self, mock_send: MagicMock) -> None:
        order = self._order()
        settle_pickup(
            tenant=self.tenant, order_id=order.pk, action="settle_and_pickup", method="pin"
        )
        mock_send.assert_not_called()


class PickupDeltaSettleTests(MadeFlowTestCase):
    """Restbedrag afrekenen na een upsell op een Mollie-vooruitbetaalde order.

    Een order die online (deels) is vooruitbetaald en er extra artikelen bij
    kreeg, heeft een openstaand saldo; de kassa rekent ALLEEN dat saldo af en
    bewaart de oorspronkelijke betaalwijze ('mollie').
    """

    def _prepaid(self, *, total: str = "9.00", prepaid: str = "6.00") -> Order:
        order = _make_pickup_order(
            self.tenant,
            self.customer,
            total=total,
            payment_method="mollie",
            status="ready_pickup",
        )
        Payment.objects.create(
            order=order,
            method="mollie",
            amount=Decimal(prepaid),
            status="paid",
            paid_at=timezone.now(),
            mollie_payment_id="tr_prepaid",
        )
        return order

    def test_outstanding_balance(self) -> None:
        order = self._prepaid()  # 9.00 totaal, 6.00 vooruitbetaald
        self.assertEqual(order.amount_paid, Decimal("6.00"))
        self.assertEqual(order.outstanding_balance, Decimal("3.00"))

    def test_delta_contant_records_only_saldo_keeps_mollie(self) -> None:
        order = self._prepaid()
        result = settle_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            action="settle_and_pickup",
            method="contant",
            expected_total=Decimal("9.00"),
        )
        result.refresh_from_db()
        self.assertEqual(result.status, "completed")
        # payment_method blijft 'mollie' (de delta overschrijft 'm niet).
        self.assertEqual(result.payment_method, "mollie")
        self.assertEqual(order.payments.filter(method="contant", status="paid").count(), 1)
        delta = order.payments.get(method="contant", status="paid")
        self.assertEqual(delta.amount, Decimal("3.00"))
        self.assertEqual(result.outstanding_balance, Decimal("0"))

    def test_delta_pin(self) -> None:
        order = self._prepaid(total="20.00", prepaid="12.50")
        settle_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            action="settle_and_pickup",
            method="pin",
            expected_total=Decimal("20.00"),
        )
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "mollie")
        self.assertEqual(order.payments.get(method="pin", status="paid").amount, Decimal("7.50"))

    def test_mark_picked_up_refused_with_outstanding(self) -> None:
        """Anti-footgun: 'Markeer afgehaald' mag niet zolang er saldo openstaat."""
        order = self._prepaid()
        with self.assertRaises(PickupSettleError):
            settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        order.refresh_from_db()
        self.assertNotEqual(order.status, "completed")
        self.assertEqual(order.payments.filter(method__in=["contant", "pin"]).count(), 0)

    def test_settle_refused_when_no_outstanding(self) -> None:
        """Geen 0-betaling: settle op een volledig betaalde order wordt geweigerd."""
        order = self._prepaid(total="9.00", prepaid="9.00")  # saldo 0
        with self.assertRaises(PickupSettleError):
            settle_pickup(
                tenant=self.tenant,
                order_id=order.pk,
                action="settle_and_pickup",
                method="contant",
                expected_total=Decimal("9.00"),
            )
        order.refresh_from_db()
        self.assertEqual(order.payments.filter(method="contant").count(), 0)

    def test_mark_picked_up_ok_when_fully_paid(self) -> None:
        """Regressie: saldo 0 -> 'Markeer afgehaald' werkt zoals altijd."""
        order = self._prepaid(total="9.00", prepaid="9.00")
        result = settle_pickup(tenant=self.tenant, order_id=order.pk, action="mark_picked_up")
        result.refresh_from_db()
        self.assertEqual(result.status, "completed")

    def test_delta_stale_expected_total_refused(self) -> None:
        """expected_total van vóór de upsell -> guard weigert, geen betaling."""
        order = self._prepaid()  # totaal nu 9.00
        with self.assertRaises(PickupSettleError):
            settle_pickup(
                tenant=self.tenant,
                order_id=order.pk,
                action="settle_and_pickup",
                method="contant",
                expected_total=Decimal("6.00"),  # oud (pre-upsell) totaal
            )
        order.refresh_from_db()
        self.assertNotEqual(order.status, "completed")
        self.assertEqual(order.payments.filter(method="contant").count(), 0)


class PickupSettleTenantIsolationTests(TwoTenantTestCase):
    def test_settle_other_tenant_order_refused(self) -> None:
        other_order = _make_pickup_order(self.other_tenant, self.other_customer, paid=True)
        with self.assertRaises(PickupSettleError):
            settle_pickup(tenant=self.tenant, order_id=other_order.pk, action="mark_picked_up")
        other_order.refresh_from_db()
        self.assertNotEqual(other_order.status, "completed")


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class PickupQrServiceTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.product = Product.objects.create(
            tenant=self.tenant, name="Brood", is_active=True, vat_category=self.vat_laag
        )
        ProductPrice.objects.create(
            product=self.product, category=self.price_category, price=Decimal("3.00")
        )

    def _order(self, **kwargs: Any) -> Order:
        return _make_pickup_order(self.tenant, self.customer, **kwargs)

    def _start(self, mock_cls: MagicMock, order: Order, receipt_email: str = "") -> PickupQrResult:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        client.payments.get.return_value = _mollie_paid_mock()
        mock_cls.return_value = client
        return start_qr_for_pickup(
            tenant=self.tenant,
            order_id=order.pk,
            redirect_url="https://kassa.test/betaald/",
            webhook_url="https://kassa.test/api/payments/webhook/",
            receipt_email=receipt_email,
        )

    @patch("payments.services.MollieClient")
    def test_start_qr_sets_marker_and_payment(self, mock_cls: MagicMock) -> None:
        order = self._order()
        result = self._start(mock_cls, order)
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
        self.assertNotEqual(order.status, "completed")
        self.assertIn("checkout.mollie.test", result.checkout_url)
        self.assertTrue(result.qr_data_uri.startswith("data:image/svg+xml"))
        self.assertEqual(order.payments.filter(mollie_payment_id=_MOLLIE_ID).count(), 1)

    @patch("payments.services.MollieClient")
    def test_redirect_url_krijgt_tracking_token(self, mock_cls: MagicMock) -> None:
        """Ook de afhaal-QR stuurt Mollie naar /betaald/<token>/."""
        order = self._order()
        self._start(mock_cls, order)
        payload = mock_cls.return_value.payments.create.call_args[0][0]
        self.assertEqual(
            payload["redirectUrl"],
            f"https://kassa.test/betaald/{order.tracking_token}/",
        )

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_webhook_completes_pickup_and_clears_marker(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        order = self._order(status="ready_pickup")
        self._start(mock_cls, order, receipt_email="klant@example.com")
        PaymentService(tenant=self.tenant).process_webhook(_MOLLIE_ID)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.kassa_settle_on_payment)
        mock_receipt.assert_called_once()

    @patch("payments.services.MollieClient")
    def test_webhook_completes_from_processing(self, mock_cls: MagicMock) -> None:
        order = self._order(status="processing")
        self._start(mock_cls, order)
        PaymentService(tenant=self.tenant).process_webhook(_MOLLIE_ID)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_delta_qr_charges_saldo_completes_no_double_bon(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        """Delta-QR op een vooruitbetaalde order: Mollie krijgt alleen het SALDO;
        de webhook rondt af met precies één bon (geen dubbele afhandeling)."""
        order = _make_pickup_order(
            self.tenant,
            self.customer,
            total="9.00",
            payment_method="mollie",
            status="ready_pickup",
        )
        # Online vooruitbetaald 6.00; na de upsell (totaal 9.00) staat 3.00 open.
        Payment.objects.create(
            order=order,
            method="mollie",
            amount=Decimal("6.00"),
            status="paid",
            paid_at=timezone.now(),
            mollie_payment_id="tr_prepaid",
        )
        self._start(mock_cls, order, receipt_email="klant@example.com")
        # Mollie wordt voor het saldo (3.00) aangesproken, niet het volle totaal.
        payload = mock_cls.return_value.payments.create.call_args[0][0]
        self.assertEqual(payload["amount"]["value"], "3.00")
        PaymentService(tenant=self.tenant).process_webhook(_MOLLIE_ID)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.kassa_settle_on_payment)
        mock_receipt.assert_called_once()  # bon precies één keer
        self.assertEqual(order.outstanding_balance, Decimal("0"))  # 6 + 3 = 9

    @patch(_RECEIPT_PATH, return_value=True)
    @patch("payments.services.MollieClient")
    def test_zero_amount_pickup_completes_with_receipt_no_mollie(
        self, mock_cls: MagicMock, mock_receipt: MagicMock
    ) -> None:
        """EUR 0-afhaalorder: direct completed + bon, geen Mollie, marker gewist."""
        order = _make_pickup_order(self.tenant, self.customer, total="0.00", status="ready_pickup")

        result = self._start(mock_cls, order, receipt_email="klant@example.com")

        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertFalse(order.kassa_settle_on_payment)
        mock_cls.return_value.payments.create.assert_not_called()
        mock_receipt.assert_called_once()
        self.assertEqual(order.payments.count(), 0)
        # checkout_url wijst naar de bedankpagina (tracking_token), niet Mollie.
        self.assertIn(str(order.tracking_token), result.checkout_url)

    @patch("payments.services.MollieClient")
    def test_start_qr_refused_when_already_paid(self, mock_cls: MagicMock) -> None:
        order = self._order(paid=True)
        with self.assertRaises(PickupSettleError):
            self._start(mock_cls, order)

    @patch("payments.services.MollieClient")
    def test_qr_idempotent_reuse(self, mock_cls: MagicMock) -> None:
        order = self._order()
        first = self._start(mock_cls, order)
        second = self._start(mock_cls, order)
        self.assertTrue(first.created)
        self.assertFalse(second.created)
        self.assertEqual(first.checkout_url, second.checkout_url)

    @patch("payments.services.MollieClient")
    def test_start_qr_total_mismatch_refused(self, mock_cls: MagicMock) -> None:
        order = self._order(total="6.00")
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        with self.assertRaises(PickupSettleError):
            start_qr_for_pickup(
                tenant=self.tenant,
                order_id=order.pk,
                redirect_url="https://kassa.test/betaald/",
                webhook_url="https://kassa.test/api/payments/webhook/",
                expected_total=Decimal("9.99"),
            )
        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)

    @patch("payments.services.MollieClient")
    def test_cancel_qr_clears_marker_keeps_order(self, mock_cls: MagicMock) -> None:
        order = self._order(status="ready_pickup")
        self._start(mock_cls, order)
        cancel_qr_for_pickup(tenant=self.tenant, order_id=order.pk)
        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)
        # Order zelf blijft staan (NIET geannuleerd, anders dan verkoop-QR).
        self.assertEqual(order.status, "ready_pickup")

    @patch("payments.services.MollieClient")
    def test_cancel_qr_refused_when_paid(self, mock_cls: MagicMock) -> None:
        order = self._order(paid=True)
        with self.assertRaises(PickupSettleError):
            cancel_qr_for_pickup(tenant=self.tenant, order_id=order.pk)

    def test_cancel_qr_refused_when_pointofsale_paid(self) -> None:
        """A4-grendel (geld-leidend): een via de pinterminal (pointofsale) betaalde
        cod-afhaal kan NIET worden afgebroken - het oude ``is_paid`` miste pointofsale
        en liet de marker na betaling alsnog wissen. Marker overleeft + anomalie gelogd."""
        order = self._order(status="ready_pickup")  # cod, nog geen betaling
        order.kassa_settle_on_payment = True
        order.save(update_fields=["kassa_settle_on_payment"])
        Payment.objects.create(
            order=order,
            method="pointofsale",
            amount=order.total,
            status="paid",
            paid_at=timezone.now(),
        )

        with self.assertRaises(PickupSettleError):
            cancel_qr_for_pickup(tenant=self.tenant, order_id=order.pk)

        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)  # marker overleeft de afbreek-poging
        self.assertTrue(
            ActivityLog.objects.filter(
                action="kassa_pickup_afbreken_geblokkeerd_geld_binnen", target_id=order.pk
            ).exists()
        )

    @patch("payments.services.MollieClient")
    def test_cancel_then_late_payment_not_completed_via_pickup(self, mock_cls: MagicMock) -> None:
        """Annuleren wist de marker; een late betaling rondt dan NIET af via het
        afhaal-pad (recoverable edge: order is betaald maar niet 'afgehaald',
        verschijnt daarna als 'Al betaald -> Markeer afgehaald')."""
        order = self._order(status="ready_pickup")
        self._start(mock_cls, order)
        cancel_qr_for_pickup(tenant=self.tenant, order_id=order.pk)
        PaymentService(tenant=self.tenant).process_webhook(_MOLLIE_ID)
        order.refresh_from_db()
        self.assertFalse(order.kassa_settle_on_payment)
        self.assertNotEqual(order.status, "completed")


@override_settings(MOLLIE_API_KEY="test_mock_key", ALLOWED_HOSTS=["*"])
class PickupViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = "test_mock_key"
        self.tenant.save(update_fields=["mollie_api_key"])
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.save(update_fields=["domain"])
        self.kassa_host = "kassa.testbakkerij.nl"
        TenantRoutingMiddleware.invalidate_cache()

        self.cashier = User.objects.create_user(username="kassa1", password="pw")  # noqa: S106
        TenantStaff.objects.create(
            user=self.cashier, tenant=self.tenant, role=TenantStaff.ROLE_CASHIER
        )
        self.cashier_client = Client()
        self.cashier_client.login(username="kassa1", password="pw")

    def _post(self, client: Client, path: str, payload: dict[str, Any]) -> Any:
        return client.post(
            path,
            data=json.dumps(payload),
            content_type="application/json",
            HTTP_HOST=self.kassa_host,
        )

    @patch("payments.services.MollieClient")
    def test_pickup_pin_cancel_endpoint_behoudt_order(self, mock_cls: MagicMock) -> None:
        """B3-endpoint: /api/pickup/pin/cancel/ zet de pin opzij + wist de marker, maar
        laat de afhaal-order staan (cashier-gated, order behouden)."""
        order = _make_pickup_order(self.tenant, self.customer, status="ready_pickup")
        order.kassa_settle_on_payment = True
        order.save(update_fields=["kassa_settle_on_payment"])
        Payment.objects.create(
            order=order,
            method=POS_METHOD,
            amount=order.total,
            status="pending",
            mollie_payment_id="tr_cancel_x",
        )
        client = MagicMock()
        cancelable = MagicMock()
        cancelable.status = "open"
        cancelable.is_cancelable = True
        client.payments.get.return_value = cancelable
        mock_cls.return_value = client

        resp = self._post(self.cashier_client, "/api/pickup/pin/cancel/", {"order_id": order.pk})

        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "ready_pickup")
        self.assertFalse(order.kassa_settle_on_payment)
        pos = order.payments.get(method=POS_METHOD)
        self.assertEqual(pos.status, "pending")  # webhook mag 'm alsnog afronden
        self.assertIsNotNone(pos.pos_set_aside_at)

    def test_landing_renders_afhalen_partial(self) -> None:
        """De shell laadt het Afhalen-paneel + de controller (render-smoke)."""
        resp = self.cashier_client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        self.assertIn("kassaAfhalen()", html)
        self.assertIn("js/kassa/afhalen.js", html)
        self.assertIn("k-afhaal-search", html)
        # Regressie-guard: een multi-line {# #} lekt als zichtbare tekst (Django
        # {# #} is single-line). Geen rauwe comment-delimiters in de output.
        self.assertNotIn("{#", html)
        self.assertNotIn("Geen blind opslaan", html)

    def test_landing_renders_upsell_button_and_sheet(self) -> None:
        """COMMIT_3: de afhaal-kaart toont de '+ Extra artikelen'-knop en de
        upsell-sheet-markup is aanwezig; de controller staat in de shell.

        De knop zit in EEN `step === 'idle'`-template (niet op payment_paid
        gegate), dus hij verschijnt op zowel de betaalde als de onbetaalde kaart.
        De picker-include + totaalregel + Klaar-knop horen tot het sheet.
        """
        resp = self.cashier_client.get("/", HTTP_HOST=self.kassa_host)
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode()
        # Knop in het actiepaneel (beide kaart-varianten via step-idle).
        self.assertIn("+ Extra artikelen", html)
        self.assertIn("k-btn-extra", html)
        # De knop zit nu in de order-detail-modal en werkt op `openOrder`.
        self.assertIn("openUpsell(openOrder)", html)
        # Sheet-markup: component-mount, gedeelde picker, totaalregel, Klaar.
        # De kale .k-upsell-head/.k-upsell-sheet zijn verwijderd (geen eigen CSS);
        # de test hangt op .k-upsell-picker (bestaat in CSS).
        self.assertIn("kassaUpsellSheet(", html)
        self.assertIn("k-upsell-picker", html)
        self.assertIn("pos-product-picker", html)
        self.assertIn("Totaal wordt:", html)
        # Controller-script geladen.
        self.assertIn("js/kassa/upsell.js", html)

    def test_cashier_mark_picked_up(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer, paid=True)
        resp = self._post(
            self.cashier_client,
            "/api/pickup/settle/",
            {"order_id": order.pk, "action": "mark_picked_up"},
        )
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")

    def test_cashier_settle_and_pickup_contant(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer)
        resp = self._post(
            self.cashier_client,
            "/api/pickup/settle/",
            {"order_id": order.pk, "action": "settle_and_pickup", "method": "contant"},
        )
        self.assertEqual(resp.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, "completed")
        self.assertEqual(order.payment_method, "contant")

    def test_settle_and_pickup_missing_method_400(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer)
        resp = self._post(
            self.cashier_client,
            "/api/pickup/settle/",
            {"order_id": order.pk, "action": "settle_and_pickup"},
        )
        self.assertEqual(resp.status_code, 400)

    def test_settle_total_mismatch_409(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer, total="6.00")
        resp = self._post(
            self.cashier_client,
            "/api/pickup/settle/",
            {
                "order_id": order.pk,
                "action": "settle_and_pickup",
                "method": "contant",
                "expected_total": "5.00",
            },
        )
        self.assertEqual(resp.status_code, 409)
        order.refresh_from_db()
        self.assertNotEqual(order.status, "completed")

    def test_mark_picked_up_unpaid_409(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer, paid=False)
        resp = self._post(
            self.cashier_client,
            "/api/pickup/settle/",
            {"order_id": order.pk, "action": "mark_picked_up"},
        )
        self.assertEqual(resp.status_code, 409)

    def test_non_cashier_settle_forbidden(self) -> None:
        order = _make_pickup_order(self.tenant, self.customer, paid=True)
        User.objects.create_user(username="norole", password="pw")  # noqa: S106
        client = Client()
        client.login(username="norole", password="pw")
        resp = self._post(
            client,
            "/api/pickup/settle/",
            {"order_id": order.pk, "action": "mark_picked_up"},
        )
        self.assertEqual(resp.status_code, 403)

    @patch("payments.services.MollieClient")
    def test_cashier_pickup_qr_start(self, mock_cls: MagicMock) -> None:
        client = MagicMock()
        client.payments.create.return_value = _mollie_create_mock()
        mock_cls.return_value = client
        order = _make_pickup_order(self.tenant, self.customer)
        resp = self._post(
            self.cashier_client,
            "/api/pickup/qr/start/",
            {"order_id": order.pk},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertIn("checkout.mollie.test", body["checkout_url"])
        order.refresh_from_db()
        self.assertTrue(order.kassa_settle_on_payment)
