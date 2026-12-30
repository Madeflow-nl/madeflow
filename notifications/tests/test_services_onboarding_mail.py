"""Service-test voor send_onboarding_test_email (COMMIT_2)."""

from __future__ import annotations

from django.core import mail

from core.test_base import MadeFlowTestCase
from notifications.services import send_onboarding_test_email


class SendOnboardingTestEmailServiceTests(MadeFlowTestCase):
    """De service zelf: één mail naar het juiste adres, via de tenant-From."""

    def test_sends_one_mail_to_recipient(self) -> None:
        sent = send_onboarding_test_email(self.tenant, "baas@bakkerij.nl")
        self.assertTrue(sent)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["baas@bakkerij.nl"])

    def test_from_uses_tenant_sender_domain(self) -> None:
        """De From komt uit het verzenddomein van de tenant (SPF/DKIM matchen)."""
        self.tenant.sender_domain = "madeflow.nl"
        self.tenant.save(update_fields=["sender_domain"])
        send_onboarding_test_email(self.tenant, "baas@bakkerij.nl")
        self.assertEqual(mail.outbox[0].from_email, "bestelling@madeflow.nl")

    def test_empty_email_sends_nothing(self) -> None:
        """Leeg adres = geen mail, fail-soft (geen exception)."""
        sent = send_onboarding_test_email(self.tenant, "")
        self.assertFalse(sent)
        self.assertEqual(len(mail.outbox), 0)
