"""RefundService voor een creditfactuur: deelbedrag, koppeling en nooit de order raken."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.utils import timezone

from core.test_base import TwoTenantTestCase
from orders.models import Invoice, Order, PickupLocation
from orders.services.credit_refund_service import on_credit_refund_status_change
from payments.models import Payment, Refund
from payments.refund_service import RefundAlreadyExistsError, RefundAmountError, RefundService


def _mollie_client(refund_status: str = "pending", refund_id: str = "re_credit") -> MagicMock:
    client = MagicMock()
    mollie_payment = MagicMock()
    mollie_payment.refunds.list.return_value = []
    mollie_refund = MagicMock(spec=["id", "status"])
    mollie_refund.id = refund_id
    mollie_refund.status = refund_status
    mollie_payment.refunds.create.return_value = mollie_refund
    client.payments.get.return_value = mollie_payment
    return client


class CreditRefundServiceTestBase(TwoTenantTestCase):
    """Webshop-order van EUR 22, betaald via Mollie, met een creditfactuur."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.is_demo = False
        self.tenant.mollie_api_key = "test_tenant_credit_key"
        self.tenant.save(update_fields=["is_demo", "mollie_api_key"])
        location = PickupLocation.objects.create(
            tenant=self.tenant, name="Winkel", type="shop", is_active=True
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("22.00"),
            pickup_date=date(2026, 10, 1),
            pickup_location=location,
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal("22.00"),
            status="paid",
            mollie_payment_id="tr_credit_order",
            paid_at=timezone.now(),
        )
        self.original = self._invoice(self.tenant, "KRS-2026-0112", is_paid=True)
        self.credit = self._invoice(
            self.tenant,
            "CN-2026-0003",
            is_credit_note=True,
            credit_for=self.original,
            total_incl_vat=Decimal("-22.00"),
        )

    def _invoice(self, tenant: Any, number: str, **kwargs: Any) -> Invoice:
        defaults: dict[str, Any] = {
            "invoice_number": number,
            "tenant": tenant,
            "invoice_date": date(2026, 10, 1),
            "due_date": date(2026, 10, 15),
            "total_excl_vat": Decimal("20.18"),
            "total_vat": Decimal("1.82"),
            "total_incl_vat": Decimal("22.00"),
        }
        defaults.update(kwargs)
        return Invoice.objects.create(**defaults)

    def _service(self, client: MagicMock) -> RefundService:
        with patch("payments.refund_service.MollieClient"):
            service = RefundService(tenant=self.tenant)
        service.client = client
        return service


class InitiateCreditRefundTest(CreditRefundServiceTestBase):
    def test_deelbedrag_naar_mollie_en_gekoppeld(self) -> None:
        client = _mollie_client()
        refund = self._service(client).initiate(
            self.payment, amount=Decimal("4.50"), credit_note=self.credit
        )
        self.assertEqual(refund.amount, Decimal("4.50"))
        self.assertEqual(refund.credit_note, self.credit)
        create_args = client.payments.get.return_value.refunds.create.call_args[0][0]
        self.assertEqual(create_args["amount"], {"currency": "EUR", "value": "4.50"})
        self.assertEqual(create_args["description"], "Creditfactuur CN-2026-0003")

    def test_bedrag_boven_restant_geweigerd_zonder_mollie_call(self) -> None:
        client = _mollie_client()
        for amount in ("22.01", "0", "-1"):
            with self.subTest(amount=amount):
                with self.assertRaises(RefundAmountError):
                    self._service(client).initiate(
                        self.payment, amount=Decimal(amount), credit_note=self.credit
                    )
        client.payments.get.assert_not_called()
        self.assertFalse(Refund.objects.filter(payment=self.payment).exists())

    def test_restant_houdt_rekening_met_eerdere_terugstorting(self) -> None:
        Refund.objects.create(
            payment=self.payment, amount=Decimal("20.00"), status=Refund.STATUS_REFUNDED
        )
        with self.assertRaises(RefundAmountError):
            self._service(_mollie_client()).initiate(
                self.payment, amount=Decimal("4.50"), credit_note=self.credit
            )

    def test_tweede_initiate_bij_actieve_refund_geen_tweede_mollie_refund(self) -> None:
        client = _mollie_client()
        service = self._service(client)
        service.initiate(self.payment, amount=Decimal("4.50"), credit_note=self.credit)
        with self.assertRaises(RefundAlreadyExistsError):
            service.initiate(self.payment, amount=Decimal("4.50"), credit_note=self.credit)
        self.assertEqual(client.payments.get.return_value.refunds.create.call_count, 1)

    def test_creditfactuur_van_andere_tenant_geweigerd(self) -> None:
        other_original = self._invoice(self.other_tenant, "OTH-2026-0001", is_paid=True)
        other_credit = self._invoice(
            self.other_tenant, "CN-2026-0001", is_credit_note=True, credit_for=other_original
        )
        client = _mollie_client()
        with self.assertRaises(ValueError):
            self._service(client).initiate(
                self.payment, amount=Decimal("4.50"), credit_note=other_credit
            )
        client.payments.get.assert_not_called()

    def test_gewone_factuur_als_credit_note_geweigerd(self) -> None:
        with self.assertRaises(ValueError):
            self._service(_mollie_client()).initiate(
                self.payment, amount=Decimal("4.50"), credit_note=self.original
            )

    def test_zonder_bedrag_ongewijzigd_hele_restant(self) -> None:
        refund = self._service(_mollie_client()).initiate(self.payment)
        self.assertEqual(refund.amount, Decimal("22.00"))
        self.assertIsNone(refund.credit_note)


class CreditRefundRaaktOrderNietTest(CreditRefundServiceTestBase):
    """Mutatietest: zonder de credit-tak in _apply_status_change wordt dit rood."""

    def test_volledige_credit_refund_zet_order_niet_op_terugbetaald(self) -> None:
        refund = self._service(_mollie_client(refund_status="refunded")).initiate(
            self.payment, amount=Decimal("22.00"), credit_note=self.credit
        )
        self.assertEqual(refund.status, Refund.STATUS_REFUNDED)
        self.order.refresh_from_db()
        self.assertIsNone(self.order.refunded_at)
        self.credit.refresh_from_db()
        self.assertIsNotNone(self.credit.refunded_at)

    def test_mislukte_credit_refund_stuurt_geen_order_mail(self) -> None:
        refund = Refund.objects.create(
            payment=self.payment,
            amount=Decimal("22.00"),
            credit_note=self.credit,
            status=Refund.STATUS_PENDING,
        )
        with patch("notifications.refund.send_refund_failed_to_owner") as order_mail:
            self._service(_mollie_client())._apply_status_change(
                refund, Refund.STATUS_PENDING, Refund.STATUS_FAILED
            )
        order_mail.assert_not_called()


class OnCreditRefundStatusChangeTest(CreditRefundServiceTestBase):
    def _refund(self) -> Refund:
        return Refund.objects.create(
            payment=self.payment, amount=Decimal("22.00"), credit_note=self.credit
        )

    def test_refunded_zet_refunded_at_eenmalig(self) -> None:
        refund = self._refund()
        on_credit_refund_status_change(refund, Refund.STATUS_PENDING, Refund.STATUS_REFUNDED)
        self.credit.refresh_from_db()
        first = self.credit.refunded_at
        self.assertIsNotNone(first)
        on_credit_refund_status_change(refund, Refund.STATUS_PENDING, Refund.STATUS_REFUNDED)
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.refunded_at, first)

    def test_andere_status_zet_niets(self) -> None:
        on_credit_refund_status_change(
            self._refund(), Refund.STATUS_QUEUED, Refund.STATUS_PROCESSING
        )
        self.credit.refresh_from_db()
        self.assertIsNone(self.credit.refunded_at)


class OrderRefundSummaryTest(CreditRefundServiceTestBase):
    """Orderdetail: een credit-refund telt mee in wat terug is, niet in de orderstatus."""

    def test_credit_refund_niet_als_order_terugbetaling(self) -> None:
        from payments.refund_totals import refund_summary

        Refund.objects.create(
            payment=self.payment,
            amount=Decimal("4.50"),
            credit_note=self.credit,
            status=Refund.STATUS_FAILED,
        )
        Refund.objects.create(
            payment=self.payment,
            amount=Decimal("5.00"),
            credit_note=self.credit,
            status=Refund.STATUS_REFUNDED,
        )
        summary = refund_summary(self.order)
        self.assertIsNone(summary["latest_refund"])
        self.assertEqual(summary["pending_amount"], Decimal("0"))
        self.assertFalse(summary["show_refund_block"])
        self.assertEqual(summary["remaining"], Decimal("17.00"))
        self.assertEqual(summary["completed"], Decimal("5.00"))

    def test_eigen_order_refund_blijft_zichtbaar(self) -> None:
        from payments.refund_totals import refund_summary

        Refund.objects.create(
            payment=self.payment, amount=Decimal("22.00"), status=Refund.STATUS_PENDING
        )
        summary = refund_summary(self.order)
        self.assertIsNotNone(summary["latest_refund"])
        self.assertTrue(summary["show_refund_block"])


class CancelDuringCreditRefundTest(CreditRefundServiceTestBase):
    """Koude blik ronde 3: annuleren terwijl een credit-refund loopt."""

    def setUp(self) -> None:
        super().setUp()
        self.credit_refund = Refund.objects.create(
            payment=self.payment,
            amount=Decimal("4.50"),
            credit_note=self.credit,
            status=Refund.STATUS_PENDING,
            mollie_refund_id="re_credit_loopt",
        )

    def test_rest_wacht_en_start_na_de_credit_refund(self) -> None:
        from orders.services.order_cancel import OrderCancelService

        attempted, error = OrderCancelService().refund_only(self.order, reason="Annulering")
        self.assertTrue(attempted)
        self.assertIsNone(error)
        waiting = Refund.objects.get(payment=self.payment, credit_note__isnull=True)
        self.assertEqual(waiting.amount, Decimal("17.50"))
        self.assertTrue(waiting.metadata["waiting_for_active_refund"])

        client = _mollie_client(refund_id="re_annulering")
        service = self._service(client)
        self.credit_refund.status = Refund.STATUS_REFUNDED
        self.credit_refund.save(update_fields=["status"])
        with (
            patch("payments.refund_service.MollieClient", return_value=client),
            self.captureOnCommitCallbacks(execute=True),
        ):
            service._apply_status_change(
                self.credit_refund, Refund.STATUS_PENDING, Refund.STATUS_REFUNDED
            )
        waiting.refresh_from_db()
        self.assertEqual(waiting.mollie_refund_id, "re_annulering")
        self.assertEqual(waiting.status, Refund.STATUS_PENDING)

    def test_tweede_annulering_zet_geen_tweede_wachtende(self) -> None:
        from orders.services.order_cancel import OrderCancelService

        OrderCancelService().refund_only(self.order)
        OrderCancelService().refund_only(self.order)
        self.assertEqual(
            Refund.objects.filter(payment=self.payment, credit_note__isnull=True).count(), 1
        )

    def test_annuleringsmail_telt_credit_refund_niet_mee(self) -> None:
        from notifications.context.order_changes import _has_active_refund, _refund_amount

        self.assertFalse(_has_active_refund(self.order))
        self.assertEqual(_refund_amount(self.order), "")


class CreditBookkeepingAndRetryAmountTest(CreditRefundServiceTestBase):
    def test_creditfactuur_gaat_naar_boekhouding_ook_zonder_mail(self) -> None:
        from orders.models import AccountingConfig
        from orders.services.accounting_sync import sync_or_queue_invoice

        self.tenant.accounting_enabled = True
        self.tenant.save(update_fields=["accounting_enabled"])
        config = AccountingConfig.objects.create(
            tenant=self.tenant, provider="moneybird", is_active=True, sync_frequency="daily"
        )
        sync_or_queue_invoice(self.credit)
        self.credit.refresh_from_db()
        self.assertEqual(self.credit.accounting_sync_status, "pending")

        config.sync_frequency = "per_invoice"
        config.save(update_fields=["sync_frequency"])
        with patch("orders.services.accounting_sync.sync_invoice") as sync:
            sync_or_queue_invoice(self.credit)
        sync.assert_called_once_with(self.credit)

    def test_zonder_koppeling_niets(self) -> None:
        from orders.services.accounting_sync import sync_or_queue_invoice

        with patch("orders.services.accounting_sync.sync_invoice") as sync:
            sync_or_queue_invoice(self.credit)
        sync.assert_not_called()
        self.credit.refresh_from_db()
        self.assertNotEqual(self.credit.accounting_sync_status, "pending")

    def test_aanmaken_zet_creditfactuur_in_de_boekhoudrij(self) -> None:
        from orders.services import credit_refund_service

        with (
            patch("orders.services.accounting_sync.sync_or_queue_invoice") as queue,
            patch.object(credit_refund_service, "start_credit_refund", return_value=MagicMock()),
            patch(
                "orders.services.credit_note_service.create_credit_note", return_value=self.credit
            ),
        ):
            credit_refund_service.create_credit_note_with_refund(self.original, [], reason="x")
        # De nooit-verstuurde betaalde factuur gaat eerst mee, daarna de creditfactuur.
        self.assertEqual([c.args[0] for c in queue.call_args_list], [self.original, self.credit])

    def test_knopbedrag_trekt_lopende_credit_refund_af(self) -> None:
        from payments.refund_totals import refund_summary

        self.order.status = "cancelled"
        self.order.save(update_fields=["status"])
        Refund.objects.create(
            payment=self.payment,
            amount=Decimal("4.50"),
            credit_note=self.credit,
            status=Refund.STATUS_PENDING,
            mollie_refund_id="re_loopt",
        )
        self.assertEqual(refund_summary(self.order)["retryable_amount"], Decimal("17.50"))

    def test_mislukte_wachtende_annuleringsrefund_op_order_mailt_bakker(self) -> None:
        from orders.services.credit_refund_service import start_next_waiting_credit_refund

        Refund.objects.create(
            payment=self.payment,
            amount=Decimal("22.00"),
            status=Refund.STATUS_REFUNDED,
            mollie_refund_id="re_alles_al_terug",
        )
        waiting = Refund.objects.create(
            payment=self.payment,
            amount=Decimal("17.50"),
            status=Refund.STATUS_QUEUED,
            metadata={"waiting_for_active_refund": True},
        )
        with patch("notifications.refund.send_refund_failed_to_owner") as faalmail:
            start_next_waiting_credit_refund(self.payment, tenant=self.tenant)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, Refund.STATUS_FAILED)
        faalmail.assert_called_once()
        self.assertEqual(faalmail.call_args[0][0], self.order)
