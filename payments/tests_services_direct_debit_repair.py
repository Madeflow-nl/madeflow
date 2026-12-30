"""Herstel van een terugboeking die er nooit was (chargeback-bug 6 okt 2026).

Het herstel mag alleen iets doen als Mollie zelf zegt: betaald, niets
teruggeboekt. Elke andere toestand laat factuur en machtiging ongemoeid.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from mollie.api.client import Client as MollieClient
from mollie.api.objects.payment import Payment as MolliePayment

from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit_repair import (
    REPAIR_DONE,
    REPAIR_NO_MANDATE,
    REPAIR_NOT_PAID,
    REPAIR_OPEN_MANDATE,
    REPAIR_REAL_CHARGEBACK,
    REPAIR_WOULD,
    repair_false_chargeback,
)

VANDAAG = date(2026, 10, 6)
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"


def _mollie(*, status: str = "paid", met_terugboeking: bool = False) -> MolliePayment:
    base = "https://api.mollie.com/v2/payments/tr_recurring1"
    links: dict[str, dict[str, str]] = {"self": {"href": base, "type": "application/hal+json"}}
    if met_terugboeking:
        links["chargebacks"] = {"href": f"{base}/chargebacks", "type": "application/hal+json"}
    data = {
        "resource": "payment",
        "id": "tr_recurring1",
        "status": status,
        "paidAt": "2026-10-06T02:24:30+00:00",
        "mandateId": "mdt_abc",
        "_links": links,
    }
    return MolliePayment(data, MollieClient())  # type: ignore[no-untyped-call]


class RepairFalseChargebackTests(FrozenTimeMixin, MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["mollie_api_key"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_CHARGED_BACK,
            mollie_mandate_id="mdt_abc",
            last_failure_reason="De klant heeft de afschrijving teruggeboekt.",
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="KRS-2026-0108",
            total_excl_vat=Decimal("16.50"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("16.50"),
            invoice_date=VANDAAG,
            due_date=VANDAAG + timedelta(days=9),
        )
        self.payment = Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("16.50"),
            status="paid",
            mollie_payment_id="tr_recurring1",
            direct_debit_mandate=self.mandate,
        )

    def test_herstelt_factuur_en_machtiging(self) -> None:
        uitkomst = repair_false_chargeback(self.payment, _mollie())

        self.assertEqual(uitkomst, REPAIR_DONE)
        self.invoice.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertEqual(self.invoice.paid_at, datetime(2026, 10, 6, 2, 24, 30, tzinfo=UTC))
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        self.assertIsNone(self.mandate.last_failure_at)
        self.assertEqual(self.mandate.last_failure_reason, "")

    def test_droogloop_schrijft_niets(self) -> None:
        uitkomst = repair_false_chargeback(self.payment, _mollie(), dry_run=True)

        self.assertEqual(uitkomst, REPAIR_WOULD)
        self.invoice.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_CHARGED_BACK)

    def test_echte_terugboeking_blijft_staan(self) -> None:
        uitkomst = repair_false_chargeback(self.payment, _mollie(met_terugboeking=True))

        self.assertEqual(uitkomst, REPAIR_REAL_CHARGEBACK)
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)

    def test_niet_betaald_bij_mollie_doet_niets(self) -> None:
        self.assertEqual(
            repair_false_chargeback(self.payment, _mollie(status="failed")), REPAIR_NOT_PAID
        )

    def test_tweede_ronde_doet_niets_meer(self) -> None:
        repair_false_chargeback(self.payment, _mollie())

        self.assertEqual(repair_false_chargeback(self.payment, _mollie()), REPAIR_NO_MANDATE)

    def test_klant_met_nieuwe_machtiging_wordt_niet_overschreven(self) -> None:
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_PENDING,
        )

        uitkomst = repair_false_chargeback(self.payment, _mollie())

        self.assertEqual(uitkomst, REPAIR_OPEN_MANDATE)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_CHARGED_BACK)

    def test_command_is_standaard_een_droogloop(self) -> None:
        with patch("payments.management.commands.herstel_valse_terugboeking.PaymentService") as cls:
            service = MagicMock()
            service.client.payments.get.return_value = _mollie()
            cls.return_value = service
            out = StringIO()
            call_command(
                "herstel_valse_terugboeking",
                "--tenant",
                self.tenant.slug,
                "tr_recurring1",
                stdout=out,
            )

        self.assertIn(REPAIR_WOULD, out.getvalue())
        self.invoice.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)

    def test_command_met_uitvoeren_herstelt(self) -> None:
        with patch("payments.management.commands.herstel_valse_terugboeking.PaymentService") as cls:
            service = MagicMock()
            service.client.payments.get.return_value = _mollie()
            cls.return_value = service
            call_command(
                "herstel_valse_terugboeking",
                "--tenant",
                self.tenant.slug,
                "tr_recurring1",
                "--uitvoeren",
                stdout=StringIO(),
            )

        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
