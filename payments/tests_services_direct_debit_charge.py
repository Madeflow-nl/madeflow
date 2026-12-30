"""De maandelijkse afschrijving (PLAN_HERHALING_INCASSO COMMIT_11).

Twee dagen na de factuurmail wordt het bedrag automatisch van de rekening
afgeschreven. Deze tests leggen vast wanneer dat wél gebeurt en, belangrijker,
wanneer niet.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
from threading import Event, Lock
from unittest.mock import MagicMock, patch

from django.db import close_old_connections, transaction
from django.test import TransactionTestCase
from django.utils import timezone
from mollie.api.error import BadRequestError, RequestError

from alerts.models import Alert
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from customers.models import Customer
from orders.models import Invoice, Order
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit import (
    CHARGE_ALREADY_PAID,
    CHARGE_CHARGED,
    CHARGE_ERROR,
    CHARGE_GATE_CLOSED,
    CHARGE_NO_MANDATE,
    CHARGE_OVER_LIMIT,
    CHARGE_PENDING_EXISTS,
    CHARGE_ZERO_AMOUNT,
    charge_due_invoices_via_mandate,
    charge_invoice_via_mandate,
)
from products.models import PriceCategory

_SERVICE = "payments.services.PaymentService"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
VANDAAG = date(2026, 5, 6)


class DirectDebitChargeFixture(FrozenTimeMixin, MadeFlowTestCase):
    """Tenant met incasso aan, klant met Mollie-id, geldig mandaat en één verstuurde factuur."""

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
        self.invoice = self._factuur()

    def _factuur(self, *, bedrag: str = "48.60", dagen_geleden: int = 2) -> Invoice:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"F-2026-{Invoice.objects.count() + 1:04d}",
            total_excl_vat=Decimal(bedrag),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal(bedrag),
            invoice_date=VANDAAG - timedelta(days=dagen_geleden),
            due_date=VANDAAG + timedelta(days=12),
            sent_at=timezone.now() - timedelta(days=dagen_geleden),
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal(bedrag),
            invoice=invoice,
        )
        return invoice

    def _mock(self, mock_cls: MagicMock) -> MagicMock:
        service = MagicMock()
        service.client.payments.create.return_value = MagicMock(id="tr_recurring1")
        mock_cls.return_value = service
        return service


class ChargeInvoiceViaMandateTests(DirectDebitChargeFixture):
    """Eén factuur afschrijven, met alle redenen om het niet te doen."""

    def test_afschrijven_maakt_een_recurring_betaling(self) -> None:
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            uitkomst = charge_invoice_via_mandate(self.invoice)

        self.assertEqual(uitkomst, CHARGE_CHARGED)
        payload = service.client.payments.create.call_args.args[0]
        self.assertEqual(payload["sequenceType"], "recurring")
        self.assertEqual(payload["customerId"], "cst_abc")
        self.assertEqual(payload["mandateId"], "mdt_abc")
        self.assertIn(self.invoice.invoice_number, payload["description"])
        self.assertIn("/api/payments/invoice-webhook/", payload["webhookUrl"])

        payment = Payment.objects.get(invoice=self.invoice)
        self.assertEqual(payment.status, "pending")
        self.assertEqual(payment.mollie_payment_id, "tr_recurring1")
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.assertEqual(payment.intent_tenant_id, self.tenant.pk)
        self.assertEqual(
            service.client.payments.create.call_args.kwargs["idempotency_key"],
            payment.idempotency_key,
        )
        # Vastleggen mét welke machtiging: achteraf is dat niet meer af te leiden.
        self.assertEqual(payment.direct_debit_mandate_id, self.mandate.pk)

    def test_poort_dicht_schrijft_nooit_af(self) -> None:
        """Misbruikscenario: een geldig mandaat is niet genoeg."""
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        with patch(_SERVICE) as mock_cls:
            uitkomst = charge_invoice_via_mandate(self.invoice)
        self.assertEqual(uitkomst, CHARGE_GATE_CLOSED)
        mock_cls.assert_not_called()

    def test_betaalde_factuur_wordt_overgeslagen(self) -> None:
        self.invoice.is_paid = True
        self.invoice.save(update_fields=["is_paid"])
        with patch(_SERVICE) as mock_cls:
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_ALREADY_PAID)
        mock_cls.assert_not_called()

    def test_ingetrokken_machtiging_schrijft_niet_af(self) -> None:
        self.mandate.status = DirectDebitMandate.STATUS_REVOKED
        self.mandate.save(update_fields=["status"])
        with patch(_SERVICE) as mock_cls:
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_NO_MANDATE)
        mock_cls.assert_not_called()

    def test_nul_euro_schrijft_niet_af(self) -> None:
        factuur = self._factuur(bedrag="0.00")
        with patch(_SERVICE) as mock_cls:
            self.assertEqual(charge_invoice_via_mandate(factuur), CHARGE_ZERO_AMOUNT)
        mock_cls.assert_not_called()

    def test_te_hoog_bedrag_meldt_de_bakker(self) -> None:
        factuur = self._factuur(bedrag="1200.00")
        with patch(_SERVICE) as mock_cls:
            self.assertEqual(charge_invoice_via_mandate(factuur), CHARGE_OVER_LIMIT)
        mock_cls.assert_not_called()
        self.assertTrue(
            Alert.objects.filter(tenant=self.tenant, alert_type="direct_debit_over_limit").exists()
        )

    def test_lopende_afschrijving_wordt_niet_verdubbeld(self) -> None:
        Payment.objects.create(invoice=self.invoice, amount=Decimal("48.60"), status="pending")
        with patch(_SERVICE) as mock_cls:
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_PENDING_EXISTS)
        mock_cls.assert_not_called()

    def test_timeout_blijft_herneembaar_met_dezelfde_sleutel(self) -> None:
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            service.client.payments.create.side_effect = [
                RequestError("response kwijt"),
                MagicMock(id="tr_alsnog"),
            ]
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_ERROR)
            eerste_key = service.client.payments.create.call_args.kwargs["idempotency_key"]
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_CHARGED)
            tweede_key = service.client.payments.create.call_args.kwargs["idempotency_key"]

        payment = Payment.objects.get(invoice=self.invoice)
        self.assertEqual(Payment.objects.filter(invoice=self.invoice).count(), 1)
        self.assertEqual(eerste_key, tweede_key)
        self.assertEqual(payment.idempotency_key, eerste_key)
        self.assertEqual(payment.provider_creation_status, "submitted")
        self.assertEqual(payment.mollie_payment_id, "tr_alsnog")

    def test_definitieve_afwijzing_opent_pas_daarna_een_nieuwe_poging(self) -> None:
        afwijzing = BadRequestError(  # type: ignore[no-untyped-call]
            {"detail": "invalid mandate", "status": 400}
        )
        with patch(_SERVICE) as mock_cls:
            service = self._mock(mock_cls)
            service.client.payments.create.side_effect = [
                afwijzing,
                MagicMock(id="tr_nieuwe_poging"),
            ]
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_ERROR)
            eerste_key = service.client.payments.create.call_args.kwargs["idempotency_key"]
            self.assertEqual(charge_invoice_via_mandate(self.invoice), CHARGE_CHARGED)
            tweede_key = service.client.payments.create.call_args.kwargs["idempotency_key"]

        self.assertNotEqual(eerste_key, tweede_key)
        self.assertEqual(Payment.objects.filter(invoice=self.invoice).count(), 2)
        eerste, tweede = Payment.objects.filter(invoice=self.invoice).order_by("pk")
        self.assertEqual(eerste.provider_creation_status, "rejected")
        self.assertEqual(eerste.status, "failed")
        self.assertEqual(tweede.provider_creation_status, "submitted")


class ParallelDirectDebitIntentTests(TransactionTestCase):
    """Twee workers delen dezelfde lokale poging en providerkey."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.create(
            name="Parallelle bakker",
            slug="parallelle-bakker",
            domain="parallel.test",
            direct_debit_enabled=True,
            mollie_api_key=_TEST_KEY,
        )
        PriceCategory.objects.create(
            tenant=self.tenant,
            name="Retail",
            slug="retail",
            display_incl_vat=True,
            is_default=True,
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Parallelle klant",
            email="parallel@example.com",
            mollie_customer_id="cst_parallel",
        )
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_parallel",
        )
        self.invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="PAR-2026-1",
            total_excl_vat=Decimal("25.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("25.00"),
            invoice_date=VANDAAG,
            due_date=VANDAAG + timedelta(days=14),
        )
        with transaction.atomic():
            Order.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status="completed",
                payment_method="on_account",
                order_date=timezone.now(),
                total=Decimal("25.00"),
                invoice=self.invoice,
            )

    def test_parallelle_aanroep_gebruikt_een_intentie_en_een_sleutel(self) -> None:
        first_at_provider = Event()
        second_at_provider = Event()
        first_finished = Event()
        call_lock = Lock()
        call_number = 0
        service = MagicMock()

        def provider_create(*args: object, **kwargs: object) -> MagicMock:
            nonlocal call_number
            with call_lock:
                call_number += 1
                this_call = call_number
            if this_call == 1:
                first_at_provider.set()
                second_at_provider.wait(timeout=5)
            else:
                second_at_provider.set()
                first_finished.wait(timeout=5)
            return MagicMock(id="tr_parallel")

        service.client.payments.create.side_effect = provider_create

        def charge(*, first: bool) -> str:
            close_old_connections()
            try:
                invoice = Invoice.objects.get(pk=self.invoice.pk)
                return charge_invoice_via_mandate(invoice)
            finally:
                if first:
                    first_finished.set()
                close_old_connections()

        with (
            patch(_SERVICE, return_value=service),
            patch("payments.services_direct_debit.logger.warning") as warnings,
        ):
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(charge, first=True)
                self.assertTrue(first_at_provider.wait(timeout=5))
                second = pool.submit(charge, first=False)
                results = [first.result(), second.result()]

        self.assertEqual(
            results,
            [CHARGE_CHARGED, CHARGE_CHARGED],
            [call.kwargs for call in warnings.call_args_list],
        )
        self.assertEqual(Payment.objects.filter(invoice=self.invoice).count(), 1)
        keys = [
            call.kwargs["idempotency_key"] for call in service.client.payments.create.call_args_list
        ]
        self.assertEqual(len(set(keys)), 1)


class ChargeDueInvoicesTests(FrozenTimeMixin, MadeFlowTestCase):
    """De ronde: wie is aan de beurt en wie nog niet."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.mollie_customer_id = "cst_abc"
        self.customer.save(update_fields=["mollie_customer_id"])
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_abc",
        )

    def _factuur(self, *, dagen_geleden: int, verstuurd: bool = True) -> Invoice:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number=f"F-2026-{Invoice.objects.count() + 100:04d}",
            total_excl_vat=Decimal("20.00"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("20.00"),
            invoice_date=VANDAAG - timedelta(days=dagen_geleden),
            due_date=VANDAAG + timedelta(days=12),
            sent_at=(timezone.now() - timedelta(days=dagen_geleden)) if verstuurd else None,
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("20.00"),
            invoice=invoice,
        )
        return invoice

    def test_factuur_van_twee_dagen_oud_wordt_afgeschreven(self) -> None:
        self._factuur(dagen_geleden=2)
        with patch(_SERVICE) as mock_cls:
            service = MagicMock()
            service.client.payments.create.return_value = MagicMock(id="tr_a")
            mock_cls.return_value = service
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)
        self.assertEqual(stats.charged, 1)

    def test_factuur_van_gisteren_wacht_nog(self) -> None:
        """De mail is de vooraankondiging; de klant krijgt twee dagen."""
        self._factuur(dagen_geleden=1)
        with patch(_SERVICE) as mock_cls:
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)
        self.assertEqual(stats.charged, 0)
        mock_cls.assert_not_called()

    def test_niet_verstuurde_factuur_wordt_nooit_afgeschreven(self) -> None:
        """Misbruikscenario: een concept-factuur is nooit aangekondigd."""
        self._factuur(dagen_geleden=5, verstuurd=False)
        with patch(_SERVICE) as mock_cls:
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)
        self.assertEqual(stats.charged, 0)
        mock_cls.assert_not_called()

    def test_dry_run_schrijft_niets(self) -> None:
        self._factuur(dagen_geleden=2)
        with patch(_SERVICE) as mock_cls:
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG, dry_run=True)
        self.assertEqual(stats.charged, 0)
        mock_cls.assert_not_called()
        self.assertEqual(Payment.objects.count(), 0)

    def test_fout_bij_een_klant_stopt_de_ronde_niet(self) -> None:
        self._factuur(dagen_geleden=2)
        self._factuur(dagen_geleden=3)
        with patch(_SERVICE) as mock_cls:
            service = MagicMock()
            service.client.payments.create.side_effect = [OSError("plat"), MagicMock(id="tr_b")]
            mock_cls.return_value = service
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)
        self.assertEqual(stats.errors, 1)
        self.assertEqual(stats.charged, 1)

    def test_poort_dicht_doet_niets(self) -> None:
        self.tenant.direct_debit_enabled = False
        self.tenant.save(update_fields=["direct_debit_enabled"])
        self._factuur(dagen_geleden=2)
        with patch(_SERVICE) as mock_cls:
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)
        self.assertEqual(stats.charged, 0)
        mock_cls.assert_not_called()

    def test_tenant_zonder_mollie_key_stopt_de_ronde_niet(self) -> None:
        """Misbruikscenario: PaymentService gooit dan ImproperlyConfigured.

        Buiten de try zou die exceptie de hele generate_invoices-lus meenemen,
        en kregen alle tenants daarna die ochtend geen facturen.
        """
        self.tenant.mollie_api_key = ""
        self.tenant.save(update_fields=["mollie_api_key"])
        self._factuur(dagen_geleden=2)

        stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)

        self.assertEqual(stats.charged, 0)
        self.assertEqual(stats.errors, 1)

    def test_onverwachte_fout_telt_als_fout_en_gaat_door(self) -> None:
        self._factuur(dagen_geleden=2)
        self._factuur(dagen_geleden=3)
        with patch(
            "payments.services_direct_debit.charge_invoice_via_mandate",
            side_effect=[RuntimeError("stuk"), "charged"],
        ):
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)

        self.assertEqual(stats.errors, 1)
        self.assertEqual(stats.charged, 1)
