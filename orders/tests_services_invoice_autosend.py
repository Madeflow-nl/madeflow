"""Tests voor de auto-verzend-beslis-service (orders/services/invoice_autosend.py).

Pure functies: invoice/account/tenant worden in-memory (unsaved) gebouwd, want
``should_auto_send`` en ``has_billing_email`` lezen alleen attributen en doen geen
DB-query. Dekt de misbruikscenario's (lege e-mail -> NO_EMAIL; per-klant uit ->
CUSTOMER_OFF) en de precedentie (tenant-vlag wint).
"""

from __future__ import annotations

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models.invoice import Invoice
from orders.services.invoice_autosend import (
    SendDecision,
    has_billing_email,
    should_auto_send,
)


class HasBillingEmailTests(MadeFlowTestCase):
    def test_email_present(self) -> None:
        invoice = Invoice(recipient_snapshot={"email": "klant@example.com"})
        self.assertTrue(has_billing_email(invoice))

    def test_email_empty(self) -> None:
        invoice = Invoice(recipient_snapshot={"email": ""})
        self.assertFalse(has_billing_email(invoice))

    def test_email_key_missing(self) -> None:
        invoice = Invoice(recipient_snapshot={"person": "Jan"})
        self.assertFalse(has_billing_email(invoice))

    def test_snapshot_none(self) -> None:
        invoice = Invoice(recipient_snapshot=None)
        self.assertFalse(has_billing_email(invoice))


class ShouldAutoSendTests(MadeFlowTestCase):
    def _decision(self, *, tenant_on: bool, customer_on: bool, email: str) -> SendDecision:
        tenant = self.tenant
        tenant.auto_send_invoices = tenant_on
        account = CustomerAccount(tenant=tenant, auto_send_invoice=customer_on)
        invoice = Invoice(recipient_snapshot={"email": email})
        return should_auto_send(invoice, account, tenant)

    def test_ok(self) -> None:
        decision = self._decision(tenant_on=True, customer_on=True, email="klant@example.com")
        self.assertEqual(decision, SendDecision.OK)

    def test_tenant_off(self) -> None:
        decision = self._decision(tenant_on=False, customer_on=True, email="klant@example.com")
        self.assertEqual(decision, SendDecision.TENANT_OFF)

    def test_customer_off(self) -> None:
        decision = self._decision(tenant_on=True, customer_on=False, email="klant@example.com")
        self.assertEqual(decision, SendDecision.CUSTOMER_OFF)

    def test_no_email(self) -> None:
        decision = self._decision(tenant_on=True, customer_on=True, email="")
        self.assertEqual(decision, SendDecision.NO_EMAIL)

    def test_tenant_off_wins_over_customer_off_and_no_email(self) -> None:
        """De tenant-vlag is de bovenste poort: uit -> TENANT_OFF, ongeacht de rest."""
        decision = self._decision(tenant_on=False, customer_on=False, email="")
        self.assertEqual(decision, SendDecision.TENANT_OFF)

    def test_customer_off_wins_over_no_email(self) -> None:
        decision = self._decision(tenant_on=True, customer_on=False, email="")
        self.assertEqual(decision, SendDecision.CUSTOMER_OFF)
