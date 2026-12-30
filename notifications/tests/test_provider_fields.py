"""Tests voor de additieve provider-velden (C4 Postmark-migratie).

Dekt: EmailDeliveryLog.provider_event_id + partial-unique-constraint (lege waarde
mag dubbel, niet-lege niet) en de Tenant.sender_domain/email_provider-override.
"""

from __future__ import annotations

from django.db import IntegrityError, transaction

from core.models import Tenant
from core.test_base import MadeFlowTestCase
from notifications.models import EmailDeliveryLog


class ProviderEventIdConstraintTests(MadeFlowTestCase):
    def _make_log(self, *, mailgun_event_id: str, provider_event_id: str = "") -> EmailDeliveryLog:
        return EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            mailgun_event_id=mailgun_event_id,
            provider_event_id=provider_event_id,
        )

    def test_provider_event_id_defaults_to_empty(self) -> None:
        log = self._make_log(mailgun_event_id="mg-1")
        self.assertEqual(log.provider_event_id, "")

    def test_lege_provider_event_id_mag_dubbel(self) -> None:
        # Het Mailgun-pad laat provider_event_id leeg; meerdere rijen mogen dat.
        self._make_log(mailgun_event_id="mg-1")
        self._make_log(mailgun_event_id="mg-2")
        self.assertEqual(EmailDeliveryLog.objects.filter(provider_event_id="").count(), 2)

    def test_dubbele_niet_lege_provider_event_id_faalt(self) -> None:
        self._make_log(mailgun_event_id="mg-1", provider_event_id="pm-abc")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._make_log(mailgun_event_id="mg-2", provider_event_id="pm-abc")

    def test_verschillende_niet_lege_provider_event_id_mag(self) -> None:
        self._make_log(mailgun_event_id="mg-1", provider_event_id="pm-abc")
        self._make_log(mailgun_event_id="mg-2", provider_event_id="pm-def")
        self.assertEqual(EmailDeliveryLog.objects.count(), 2)


class MailgunEventIdConstraintTests(MadeFlowTestCase):
    """mailgun_event_id is partial-unique (C7a): leeg mag dubbel (Postmark-pad),
    niet-leeg blijft uniek (Mailgun-pad)."""

    def _make_log(
        self, *, mailgun_event_id: str = "", provider_event_id: str = ""
    ) -> EmailDeliveryLog:
        return EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="bakery.test",
            mailgun_event_id=mailgun_event_id,
            provider_event_id=provider_event_id,
        )

    def test_lege_mailgun_event_id_mag_dubbel(self) -> None:
        # Het Postmark-pad laat mailgun_event_id leeg; meerdere rijen mogen dat.
        self._make_log(provider_event_id="pm-1")
        self._make_log(provider_event_id="pm-2")
        self.assertEqual(EmailDeliveryLog.objects.filter(mailgun_event_id="").count(), 2)

    def test_dubbele_niet_lege_mailgun_event_id_faalt(self) -> None:
        self._make_log(mailgun_event_id="mg-dup")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                self._make_log(mailgun_event_id="mg-dup")


class TenantProviderOverrideFieldsTests(MadeFlowTestCase):
    def test_email_provider_default_is_leeg(self) -> None:
        # Leeg = volg de globale EMAIL_PROVIDER-default.
        self.assertEqual(self.tenant.email_provider, "")

    def test_sender_domain_default_is_leeg(self) -> None:
        self.assertEqual(self.tenant.sender_domain, "")

    def test_velden_zijn_persistent(self) -> None:
        self.tenant.email_provider = "postmark"
        self.tenant.sender_domain = "mg.bakery.test"
        self.tenant.save(update_fields=["email_provider", "sender_domain"])
        reloaded = Tenant.objects.get(pk=self.tenant.pk)
        self.assertEqual(reloaded.email_provider, "postmark")
        self.assertEqual(reloaded.sender_domain, "mg.bakery.test")
