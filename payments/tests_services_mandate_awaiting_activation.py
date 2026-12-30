"""Machtiging die wacht op activatie schrijft nooit af (PLAN_VASTE_BESTELLING_ALS_GAST COMMIT_02).

Een gast betaalt in de checkout de eerste bestelling als eerste incassobetaling.
Die machtiging bestaat dan bij Mollie, maar de klik in de mail (het bewijs dat de
mailbox van de klant is) ontbreekt nog. Tot die klik telt ze nergens mee: geen
afschrijving, geen blokkade van de machtiging van de echte klant, geen badge.

Zie ``docs/features/vaste-bestelling-als-gast.md``.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.utils import timezone

from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from orders.models import Invoice, Order
from payments.models import DirectDebitMandate, Payment
from payments.services_direct_debit import (
    CHARGE_NO_MANDATE,
    charge_due_invoices_via_mandate,
    charge_invoice_via_mandate,
    invoice_will_be_debited,
    mandate_display,
    open_mandate_for,
    valid_mandate_for,
)

_SERVICE = "payments.services.PaymentService"
_TEST_KEY = "test_aBcD1234567890aBcD1234567890xy"
VANDAAG = date(2026, 5, 6)


class AwaitingActivationFixture(FrozenTimeMixin, TwoTenantTestCase):
    """Klant met Mollie-id, een gemailde factuur en een machtiging die wacht op activatie."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.direct_debit_enabled = True
        self.tenant.mollie_api_key = _TEST_KEY
        self.tenant.save(update_fields=["direct_debit_enabled", "mollie_api_key"])
        self.customer.mollie_customer_id = "cst_abc"
        self.customer.save(update_fields=["mollie_customer_id"])
        # Het ergste geval: de webhook is al binnen, dus het Mollie-mandaat-id staat er.
        self.wachtend = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
            mollie_mandate_id="mdt_gast",
        )
        self.invoice = self._factuur()

    def _factuur(self) -> Invoice:
        invoice = Invoice.objects.create(
            tenant=self.tenant,
            invoice_number="F-2026-0001",
            total_excl_vat=Decimal("48.60"),
            total_vat=Decimal("0.00"),
            total_incl_vat=Decimal("48.60"),
            invoice_date=VANDAAG - timedelta(days=2),
            due_date=VANDAAG + timedelta(days=12),
            sent_at=timezone.now() - timedelta(days=2),
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="completed",
            payment_method="on_account",
            order_date=timezone.now(),
            total=Decimal("48.60"),
            invoice=invoice,
        )
        return invoice


class GeenAfschrijvingTests(AwaitingActivationFixture):
    """Openstaande facturen van dit klantrecord blijven onaangeroerd."""

    def test_factuur_wordt_niet_afgeschreven(self) -> None:
        with patch(_SERVICE) as mock_cls:
            uitkomst = charge_invoice_via_mandate(self.invoice)

        self.assertEqual(uitkomst, CHARGE_NO_MANDATE)
        mock_cls.assert_not_called()
        self.assertFalse(Payment.objects.filter(invoice=self.invoice).exists())

    def test_incassoronde_schrijft_niets_af(self) -> None:
        with patch(_SERVICE) as mock_cls:
            stats = charge_due_invoices_via_mandate(self.tenant, VANDAAG)

        self.assertEqual(stats.charged, 0)
        mock_cls.assert_not_called()
        self.assertFalse(Payment.objects.filter(invoice=self.invoice).exists())

    def test_factuurmail_kondigt_geen_afschrijving_aan(self) -> None:
        self.assertFalse(invoice_will_be_debited(self.invoice))


class LookupTests(AwaitingActivationFixture):
    """Geen enkele lookup geeft de wachtende machtiging terug."""

    def test_valid_mandate_for_negeert_hem(self) -> None:
        self.assertIsNone(valid_mandate_for(self.customer))

    def test_open_mandate_for_negeert_hem(self) -> None:
        self.assertIsNone(open_mandate_for(self.customer))

    def test_eigen_pending_machtiging_mag_ernaast_bestaan(self) -> None:
        eigen = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_PENDING,
        )

        self.assertEqual(open_mandate_for(self.customer), eigen)

    def test_eigen_geldige_machtiging_blijft_de_afschrijfmachtiging(self) -> None:
        eigen = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_eigen",
        )

        self.assertEqual(valid_mandate_for(self.customer), eigen)
        self.assertEqual(open_mandate_for(self.customer), eigen)

    def test_twee_wachtende_machtigingen_botsen_niet(self) -> None:
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
        )

        self.assertEqual(
            DirectDebitMandate.objects.for_tenant(self.tenant)
            .filter(status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
            .count(),
            2,
        )

    def test_andere_bakkerij_ziet_hem_niet(self) -> None:
        eigen = DirectDebitMandate.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status=DirectDebitMandate.STATUS_PENDING,
        )

        self.assertEqual(open_mandate_for(self.other_customer), eigen)
        self.assertFalse(
            DirectDebitMandate.objects.for_tenant(self.other_tenant)
            .filter(status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION)
            .exists()
        )


class BadgeTests(AwaitingActivationFixture):
    """De bakker ziet de machtiging pas als die na de klik echt van de klant is."""

    def test_zonder_andere_machtiging_geen_badge(self) -> None:
        self.assertIsNone(mandate_display(self.customer))

    def test_eerdere_geldige_machtiging_blijft_zichtbaar(self) -> None:
        DirectDebitMandate.objects.filter(pk=self.wachtend.pk).delete()
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
            mollie_mandate_id="mdt_eigen",
        )
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_AWAITING_ACTIVATION,
        )

        weergave = mandate_display(self.customer)

        self.assertIsNotNone(weergave)
        assert weergave is not None
        self.assertEqual(weergave.status, DirectDebitMandate.STATUS_VALID)
