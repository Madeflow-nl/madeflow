"""Tests voor het incasso-datamodel (PLAN_HERHALING_INCASSO COMMIT_1).

Additief fundament: DirectDebitMandate, Customer.mollie_customer_id, de
platform-poort Tenant.direct_debit_enabled en de keuze `direct_debit` op de
herhaling-template. Nog geen service-, view- of UI-code.

Zie ``docs/features/herhaling-incasso.md``.
"""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from payments.models import DirectDebitMandate
from recurring_orders.models.template import PAYMENT_METHOD_CHOICES


class DirectDebitMandateModelTests(MadeFlowTestCase):
    """Een mandaat start als aanvraag en er kan er maar één tegelijk lopen."""

    def test_attempt_start_op_een(self) -> None:
        """De eerste poging is poging 1, zodat een tweede zichtbaar oploopt."""
        mandate = DirectDebitMandate.objects.create(tenant=self.tenant, customer=self.customer)
        self.assertEqual(mandate.attempt, 1)
        self.assertEqual(mandate.status, DirectDebitMandate.STATUS_PENDING)
        self.assertEqual(mandate.mollie_mandate_id, "")
        self.assertIsNone(mandate.confirmed_at)

    def test_tweede_open_mandaat_faalt(self) -> None:
        """Twee lopende machtigingen voor dezelfde klant kan niet: welke zou er afschrijven?"""
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_PENDING,
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            DirectDebitMandate.objects.create(
                tenant=self.tenant,
                customer=self.customer,
                status=DirectDebitMandate.STATUS_VALID,
            )

    def test_afgesloten_mandaat_blokkeert_nieuw_mandaat_niet(self) -> None:
        """Na intrekken moet een klant opnieuw kunnen machtigen."""
        DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_REVOKED,
        )
        nieuw = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_PENDING,
        )
        self.assertEqual(
            DirectDebitMandate.objects.for_tenant(self.tenant).count(),
            2,
        )
        self.assertEqual(nieuw.status, DirectDebitMandate.STATUS_PENDING)

    def test_open_statussen_zijn_pending_en_valid(self) -> None:
        """De constraint bewaakt precies deze twee statussen."""
        self.assertEqual(
            DirectDebitMandate.OPEN_STATUSES,
            ("pending", "valid"),
        )

    def test_customer_krijgt_mollie_customer_id(self) -> None:
        """Het Mollie-klant-id is leeg tot de eerste bevestiging en is geen secret."""
        self.assertEqual(self.customer.mollie_customer_id, "")
        self.customer.mollie_customer_id = "cst_8wmqcHMN4U"
        self.customer.save(update_fields=["mollie_customer_id"])
        opnieuw = Customer.objects.for_tenant(self.tenant).get(pk=self.customer.pk)
        self.assertEqual(opnieuw.mollie_customer_id, "cst_8wmqcHMN4U")

    def test_platform_poort_staat_standaard_uit(self) -> None:
        """Zonder afname bestaat de keuze niet voor een bakkerij."""
        self.assertFalse(self.tenant.direct_debit_enabled)


class DirectDebitMandateTenantScopingTests(TwoTenantTestCase):
    """Een machtiging van de ene bakkerij is onzichtbaar voor de andere."""

    def test_for_tenant_filtert_andere_tenant_weg(self) -> None:
        eigen = DirectDebitMandate.objects.create(tenant=self.tenant, customer=self.customer)
        vreemd = DirectDebitMandate.objects.create(
            tenant=self.other_tenant, customer=self.other_customer
        )

        eigen_ids = set(
            DirectDebitMandate.objects.for_tenant(self.tenant).values_list("id", flat=True)
        )
        andere_ids = set(
            DirectDebitMandate.objects.for_tenant(self.other_tenant).values_list("id", flat=True)
        )

        self.assertEqual(eigen_ids, {eigen.id})
        self.assertEqual(andere_ids, {vreemd.id})

    def test_zelfde_klantnaam_bij_twee_tenants_mag(self) -> None:
        """De constraint is per tenant, niet platform-breed."""
        DirectDebitMandate.objects.create(tenant=self.tenant, customer=self.customer)
        DirectDebitMandate.objects.create(tenant=self.other_tenant, customer=self.other_customer)
        self.assertEqual(DirectDebitMandate.objects.count(), 2)


class RecurringPaymentMethodChoicesTests(MadeFlowTestCase):
    """De keuze leeft op de herhaling-template; de order blijft ongemoeid."""

    def test_template_keuzelijst_bevat_direct_debit(self) -> None:
        codes = {code for code, _ in PAYMENT_METHOD_CHOICES}
        self.assertIn("direct_debit", codes)
        labels = dict(PAYMENT_METHOD_CHOICES)
        self.assertEqual(labels["direct_debit"], "Automatische incasso")

    def test_order_keuzelijst_ongewijzigd(self) -> None:
        """Guard: de order krijgt geen eigen incasso-code (zie feature-doc)."""
        codes = [code for code, _ in Order.PAYMENT_METHOD_CHOICES]
        # Negen: "ccv" (CCV_1c) en "cadeaubon" (betaald met een cadeaubon) kwamen erbij.
        self.assertEqual(len(codes), 9)
        self.assertNotIn("direct_debit", codes)
