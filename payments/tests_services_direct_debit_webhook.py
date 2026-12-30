"""Webhook van een automatische afschrijving (PLAN_HERHALING_INCASSO COMMIT_13).

Drie uitkomsten die allemaal geld betreffen: betaald, mislukt en teruggeboekt.
Bij een terugboeking staat de factuur weer open en is de machtiging gestopt: er
is geen geld, en niemand mag denken van wel.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.utils import timezone
from mollie.api.client import Client as MollieClient
from mollie.api.error import RequestError
from mollie.api.objects.payment import Payment as MolliePayment

from alerts.models import Alert
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from orders.models import Invoice, Order
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit import (
    CHARGE_ERROR,
    INVOICE_CHARGED_BACK,
    INVOICE_FAILED,
    INVOICE_PAID,
    charge_invoice_via_mandate,
    handle_invoice_payment_status,
    process_invoice_direct_debit_webhook,
)

_SERVICE = "payments.services.PaymentService"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
VANDAAG = date(2026, 5, 6)


def _mollie(status: str, *, chargebacks: bool = False, failure: str = "") -> MagicMock:
    obj = MagicMock()
    obj.status = status
    obj.has_chargebacks.return_value = chargebacks
    obj.failure_reason = failure
    obj.details = "Onvoldoende saldo" if status == "failed" else ""
    return obj


def _echt_mollie_object(*, met_terugboeking: bool = False) -> MolliePayment:
    """Een betaald Mollie-object zoals de API hem teruggeeft, zonder mock."""
    base = "https://api.mollie.com/v2/payments/tr_recurring1"
    links: dict[str, dict[str, str]] = {"self": {"href": base, "type": "application/hal+json"}}
    if met_terugboeking:
        links["chargebacks"] = {"href": f"{base}/chargebacks", "type": "application/hal+json"}
    data = {"resource": "payment", "id": "tr_recurring1", "status": "paid", "_links": links}
    return MolliePayment(data, MollieClient())  # type: ignore[no-untyped-call]


class InvoiceDirectDebitWebhookTests(FrozenTimeMixin, MadeFlowTestCase):
    """Wat er met factuur en machtiging gebeurt bij elke uitkomst."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.mollie_customer_id = "cst_abc"
        self.customer.save(update_fields=["mollie_customer_id"])
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0001",
            total_excl_vat=Decimal("48.60"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("48.60"),
            invoice_date=VANDAAG,
            due_date=VANDAAG + timedelta(days=14),
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("48.60"),
            invoice=self.invoice,
        )
        self.payment = Payment.objects.create(
            invoice=self.invoice,
            amount=Decimal("48.60"),
            status="pending",
            mollie_payment_id="tr_recurring1",
            direct_debit_mandate=self.mandate,
        )

    def test_betaald_zet_de_factuur_op_betaald(self) -> None:
        uitkomst = handle_invoice_payment_status(self.payment, _mollie("paid"))

        self.assertEqual(uitkomst, INVOICE_PAID)
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertIsNotNone(self.invoice.paid_at)

    def test_mislukt_laat_de_factuur_open_en_meldt_de_bakker(self) -> None:
        uitkomst = handle_invoice_payment_status(self.payment, _mollie("failed"))

        self.assertEqual(uitkomst, INVOICE_FAILED)
        self.invoice.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
        self.assertIsNotNone(self.mandate.last_failure_at)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        self.assertTrue(
            Alert.objects.filter(tenant=self.tenant, alert_type="direct_debit_failed").exists()
        )

    def test_mandaatfout_stopt_de_machtiging(self) -> None:
        """Opnieuw proberen heeft geen zin als de machtiging zelf weg is."""
        handle_invoice_payment_status(self.payment, _mollie("failed", failure="invalid_mandate"))

        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)

    def test_terugboeking_zet_de_factuur_terug_op_open(self) -> None:
        self.invoice.is_paid = True
        self.invoice.paid_at = timezone.now()
        self.invoice.save(update_fields=["is_paid", "paid_at"])

        uitkomst = handle_invoice_payment_status(self.payment, _mollie("paid", chargebacks=True))

        self.assertEqual(uitkomst, INVOICE_CHARGED_BACK)
        self.invoice.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertFalse(self.invoice.is_paid)
        self.assertIsNone(self.invoice.paid_at)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_CHARGED_BACK)
        self.assertTrue(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="direct_debit_charged_back"
            ).exists()
        )

    def test_echt_mollie_object_zonder_terugboeking_telt_als_betaald(self) -> None:
        """Het echte Mollie-object, geen nabootsing: zo ging het mis op 6 okt 2026.

        ``payment.chargebacks`` is bij Mollie een opvraag-endpoint en dus altijd
        waar; alleen de ``chargebacks``-link zegt of er echt iets is teruggeboekt.
        """
        uitkomst = handle_invoice_payment_status(self.payment, _echt_mollie_object())

        self.assertEqual(uitkomst, INVOICE_PAID)
        self.invoice.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_VALID)
        self.assertFalse(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="direct_debit_charged_back"
            ).exists()
        )

    def test_echt_mollie_object_met_terugboeking_telt_als_teruggeboekt(self) -> None:
        uitkomst = handle_invoice_payment_status(
            self.payment, _echt_mollie_object(met_terugboeking=True)
        )

        self.assertEqual(uitkomst, INVOICE_CHARGED_BACK)
        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_CHARGED_BACK)

    def test_tweede_webhook_verandert_niets(self) -> None:
        handle_invoice_payment_status(self.payment, _mollie("paid"))
        self.invoice.refresh_from_db()
        eerste_betaalmoment = self.invoice.paid_at

        handle_invoice_payment_status(self.payment, _mollie("paid"))

        self.invoice.refresh_from_db()
        self.assertEqual(self.invoice.paid_at, eerste_betaalmoment)

    def test_webhook_haalt_de_status_bij_mollie_op(self) -> None:
        """De webhook-body wordt nooit geloofd."""
        with patch(_SERVICE) as mock_cls:
            service = MagicMock()
            service.client.payments.get.return_value = _mollie("paid")
            mock_cls.return_value = service
            uitkomst = process_invoice_direct_debit_webhook("tr_recurring1")

        service.client.payments.get.assert_called_once_with("tr_recurring1")
        self.assertEqual(uitkomst, INVOICE_PAID)
        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, "paid")

    def test_webhook_adopteert_intentie_na_verloren_create_response(self) -> None:
        self.payment.delete()
        with patch(_SERVICE) as mock_cls:
            service = MagicMock()
            service.client.payments.create.side_effect = RequestError("response kwijt")
            mock_cls.return_value = service

            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_ERROR)
            payload = service.client.payments.create.call_args.args[0]
            remote = _mollie("paid")
            remote.id = "tr_response_kwijt"
            remote.metadata = payload["metadata"]
            service.client.payments.get.return_value = remote

            uitkomst = process_invoice_direct_debit_webhook("tr_response_kwijt", tenant=self.tenant)

        self.assertEqual(uitkomst, INVOICE_PAID)
        payment = Payment.objects.get(invoice=self.invoice)
        self.assertEqual(payment.mollie_payment_id, "tr_response_kwijt")
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.invoice.refresh_from_db()
        self.assertTrue(self.invoice.is_paid)

    def test_responseverlies_wordt_nooit_door_andere_tenant_geadopteerd(self) -> None:
        self.payment.delete()
        with patch(_SERVICE) as mock_cls:
            service = MagicMock()
            service.client.payments.create.side_effect = RequestError("response kwijt")
            mock_cls.return_value = service
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_ERROR)
            payload = service.client.payments.create.call_args.args[0]

            andere = Tenant.objects.create(
                name="Andere bakker",
                slug="andere-incasso-bakker",
                domain="andere-incasso.test",
                mollie_api_key=_TEST_KEY,
            )
            remote = _mollie("paid")
            remote.id = "tr_verkeerde_tenant"
            remote.metadata = payload["metadata"]
            service.client.payments.get.return_value = remote

            self.assertIsNone(
                process_invoice_direct_debit_webhook("tr_verkeerde_tenant", tenant=andere)
            )

        payment = Payment.objects.get(invoice=self.invoice)
        self.assertIsNone(payment.mollie_payment_id)

    def test_onbekende_betaling_laat_het_andere_pad_door(self) -> None:
        """None betekent: dit is geen incasso-betaling, doe je eigen ding."""
        with patch(_SERVICE) as mock_cls:
            self.assertIsNone(process_invoice_direct_debit_webhook("tr_bestaat_niet"))
        mock_cls.assert_not_called()

    def test_order_betaling_is_geen_incasso_betaling(self) -> None:
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            payment_method="mollie",
            order_date=timezone.now(),
            total=Decimal("5.00"),
        )
        Payment.objects.create(
            order=order,
            amount=Decimal("5.00"),
            status="pending",
            mollie_payment_id="tr_order1",
        )
        with patch(_SERVICE) as mock_cls:
            self.assertIsNone(process_invoice_direct_debit_webhook("tr_order1"))
        mock_cls.assert_not_called()

    def test_late_webhook_raakt_een_verse_machtiging_niet(self) -> None:
        """Het scenario dat de FK oplost.

        Twee facturen in dezelfde ronde afgeschreven. De eerste gaat kapot met
        een mandaatfout, de bakker vraagt een nieuwe machtiging aan en de klant
        bevestigt die. De late webhook van de TWEEDE afschrijving mag die verse
        machtiging niet intrekken: hij hoort bij het oude mandaat.
        """
        self.mandate.status = DirectDebitMandate.STATUS_REVOKED
        self.mandate.save(update_fields=["status"])
        vers = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_vers",
        )

        handle_invoice_payment_status(self.payment, _mollie("failed", failure="invalid_mandate"))

        vers.refresh_from_db()
        self.mandate.refresh_from_db()
        self.assertEqual(vers.status, DirectDebitMandate.STATUS_VALID)
        self.assertEqual(self.mandate.last_failure_reason, "Onvoldoende saldo")

    def test_zonder_vastgelegde_machtiging_valt_hij_terug_op_het_mollie_id(self) -> None:
        """Betalingen van vóór de FK houden het oude gedrag."""
        Payment.objects.filter(pk=self.payment.pk).update(direct_debit_mandate=None)
        self.payment.refresh_from_db()

        handle_invoice_payment_status(self.payment, _mollie("failed", failure="invalid_mandate"))

        self.mandate.refresh_from_db()
        self.assertEqual(self.mandate.status, DirectDebitMandate.STATUS_REVOKED)
