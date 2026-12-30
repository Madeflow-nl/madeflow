"""De bakkersmelding bij een bevestigde machtiging (PLAN_HERHALING_INCASSO COMMIT_8).

De bakker hoort het via het kanaal dat hij zelf koos: de bel, een mail, of
allebei.

Zie docs/features/herhaling-incasso.md.
"""

from __future__ import annotations

from django.core import mail

from accounts.models import CustomerAccount
from alerts.models import Alert
from core.test_base import FrozenTimeMixin, MadeFlowTestCase
from payments.models import DirectDebitMandate
from recurring_orders.services.mandate import notify_tenant_mandate_confirmed


class NotifyTenantMandateConfirmedTests(FrozenTimeMixin, MadeFlowTestCase):
    """De bakker hoort het via het kanaal dat hij koos."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.name = "Marieke de Vries"
        self.customer.email = "marieke@example.com"
        self.customer.save(update_fields=["name", "email"])
        CustomerAccount.objects.create(user=self.user, customer=self.customer, tenant=self.tenant)
        self.mandate = DirectDebitMandate.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status=DirectDebitMandate.STATUS_VALID,
        )

    def _met_voorkeur(self, voorkeur: str) -> None:
        self.tenant.notification_preference = voorkeur
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["notification_preference", "notification_email"])

    def test_inbox_geeft_alleen_een_melding(self) -> None:
        self._met_voorkeur("inbox")
        notify_tenant_mandate_confirmed(self.mandate)
        self.assertEqual(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="recurring_mandate_confirmed"
            ).count(),
            1,
        )
        self.assertEqual(len(mail.outbox), 0)

    def test_email_geeft_alleen_een_mail(self) -> None:
        self._met_voorkeur("email")
        notify_tenant_mandate_confirmed(self.mandate)
        self.assertEqual(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="recurring_mandate_confirmed"
            ).count(),
            0,
        )
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Marieke de Vries", mail.outbox[0].subject)

    def test_both_geeft_allebei(self) -> None:
        self._met_voorkeur("both")
        notify_tenant_mandate_confirmed(self.mandate)
        self.assertEqual(
            Alert.objects.filter(
                tenant=self.tenant, alert_type="recurring_mandate_confirmed"
            ).count(),
            1,
        )
        self.assertEqual(len(mail.outbox), 1)
