"""Comprehensive tests for Mailgun webhook, alerts, customer flagging, and baker notifications."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from decimal import Decimal
from typing import Any
from unittest.mock import MagicMock, patch

from django.test import Client, override_settings
from django.urls import reverse
from django.utils import timezone

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from notifications.models import EmailDeliveryLog
from notifications.webhook_service import (
    create_bounce_alert,
    create_spam_complaint_alert,
    get_delivery_status_for_order,
)
from orders.models import Order

SIGNING_KEY = "test-webhook-signing-key-12345"
WEBHOOK_URL = "/notifications/webhooks/mailgun/"


def _make_signature(
    signing_key: str = SIGNING_KEY,
    timestamp: str | None = None,
    token: str = "unique-token-abc",  # noqa: S107
) -> dict[str, str]:
    """Build a valid Mailgun HMAC-SHA256 signature dict."""
    ts = timestamp or str(int(time.time()))
    sig = hmac.new(
        key=signing_key.encode(),
        msg=f"{ts}{token}".encode(),
        digestmod=hashlib.sha256,
    ).hexdigest()
    return {"timestamp": ts, "token": token, "signature": sig}


def _make_payload(
    event: str = "failed",
    severity: str = "permanent",
    recipient: str = "klant@example.com",
    event_id: str = "evt-001",
    tenant_id: str = "1",
    email_type: str = "order_confirmation",
    order_id: str = "",
    invoice_id: str = "",
    sender: str = "noreply@mg.koekenhuis.example",
    error_code: str = "550",
    error_message: str = "mailbox does not exist",
    signing_key: str = SIGNING_KEY,
) -> dict[str, Any]:
    """Build a complete Mailgun webhook payload with valid signature."""
    user_vars: dict[str, str] = {"tenant_id": tenant_id, "email_type": email_type}
    if order_id:
        user_vars["order_id"] = order_id
    if invoice_id:
        user_vars["invoice_id"] = invoice_id

    return {
        "signature": _make_signature(signing_key),
        "event-data": {
            "id": event_id,
            "event": event,
            "severity": severity,
            "recipient": recipient,
            "envelope": {"sender": sender},
            "user-variables": user_vars,
            "delivery-status": {
                "code": error_code,
                "message": error_message,
            },
        },
    }


# ---------------------------------------------------------------------------
# Signature verification
# ---------------------------------------------------------------------------


@override_settings(MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
class MailgunWebhookSignatureTests(MadeFlowTestCase):
    """Signature verificatie."""

    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()  # unauthenticated — webhook is CSRF-exempt

    def test_valid_signature_accepted(self) -> None:
        """Geldige HMAC-SHA256 signature geeft 200."""
        payload = _make_payload(event="delivered", event_id="sig-ok")
        resp = self.anon.post(WEBHOOK_URL, json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 200)

    def test_invalid_signature_rejected(self) -> None:
        """Ongeldige signature geeft 403."""
        payload = _make_payload()
        payload["signature"]["signature"] = "bad-sig"
        resp = self.anon.post(WEBHOOK_URL, json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 403)

    def test_expired_timestamp_rejected(self) -> None:
        """Timestamp ouder dan 5 minuten geeft 403."""
        old_ts = str(int(time.time()) - 600)
        payload = _make_payload()
        payload["signature"] = _make_signature(timestamp=old_ts)
        resp = self.anon.post(WEBHOOK_URL, json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 403)

    @override_settings(MAILGUN_WEBHOOK_SIGNING_KEY="")
    def test_missing_signing_key_rejected(self) -> None:
        """Geen signing key geconfigureerd geeft 403."""
        payload = _make_payload()
        resp = self.anon.post(WEBHOOK_URL, json.dumps(payload), content_type="application/json")
        self.assertEqual(resp.status_code, 403)


# ---------------------------------------------------------------------------
# Event processing
# ---------------------------------------------------------------------------


@override_settings(MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
class MailgunWebhookEventTests(MadeFlowTestCase):
    """Event processing en log aanmaak."""

    def setUp(self) -> None:
        super().setUp()
        self.anon = Client()
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.notification_preference = "both"
        self.tenant.save(update_fields=["notification_email", "notification_preference"])

    def _post(self, payload: dict[str, Any]) -> int:
        resp = self.anon.post(WEBHOOK_URL, json.dumps(payload), content_type="application/json")
        return resp.status_code

    @patch("notifications.services.send_email", return_value=True)
    def test_hard_bounce_creates_log_and_alert(self, mock_send: MagicMock) -> None:
        """permanent_fail maakt EmailDeliveryLog + alert type email_hard_bounce."""
        payload = _make_payload(
            event="failed",
            severity="permanent",
            event_id="hb-1",
            email_type="order_confirmation",
        )
        self.assertEqual(self._post(payload), 200)

        log = EmailDeliveryLog.objects.get(mailgun_event_id="hb-1")
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.PERMANENT_FAIL)

        alert = Alert.objects.filter(tenant=self.tenant, alert_type="email_hard_bounce").first()
        self.assertIsNotNone(alert)

    @patch("notifications.services.send_email", return_value=True)
    def test_hard_bounce_flags_customer_email_invalid(self, mock_send: MagicMock) -> None:
        """permanent_fail zet email_invalid=True op de klant."""
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

        payload = _make_payload(event_id="hb-flag")
        self.assertEqual(self._post(payload), 200)

        self.customer.refresh_from_db()
        self.assertTrue(self.customer.email_invalid)
        self.assertIsNotNone(self.customer.email_invalid_at)

    @patch("notifications.services.send_email", return_value=True)
    def test_soft_bounce_logs_maar_meldt_nog_niet(self, mock_send: MagicMock) -> None:
        """temporary_fail maakt een log die WACHT; de melding volgt pas via de sweep.

        Een tijdelijke weigering kan seconden later worden ingehaald door een
        geslaagde bezorging van dezelfde mail. Meteen melden levert dan een
        alarm over post die gewoon is aangekomen.
        """
        payload = _make_payload(
            event="failed",
            severity="temporary",
            event_id="sb-1",
            error_code="421",
            error_message="try again later",
        )
        self.assertEqual(self._post(payload), 200)

        log = EmailDeliveryLog.objects.get(mailgun_event_id="sb-1")
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.TEMPORARY_FAIL)
        self.assertEqual(log.alert_state, EmailDeliveryLog.AlertState.PENDING)
        self.assertFalse(
            Alert.objects.filter(tenant=self.tenant, alert_type="email_soft_bounce").exists()
        )

    @patch("notifications.services.send_email", return_value=True)
    def test_soft_bounce_does_not_flag_customer(self, mock_send: MagicMock) -> None:
        """temporary_fail raakt email_invalid NIET aan."""
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

        payload = _make_payload(
            event="failed",
            severity="temporary",
            event_id="sb-noflag",
        )
        self.assertEqual(self._post(payload), 200)

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.email_invalid)

    @patch("notifications.services.send_email", return_value=True)
    def test_rbl_permanent_fail_does_not_flag_customer(self, mock_send: MagicMock) -> None:
        """RBL-bounce met code 550 mag de klant NIET als email_invalid markeren.

        Misbruikscenario (Mirjam-geval): de oude code-eerst mapping flagde
        elke permanent_fail. classify_bounce ziet de RBL-keywords en kiest
        VERZENDER_GEBLOKKEERD, met flags_customer=False.
        """
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

        payload = _make_payload(
            event="failed",
            severity="permanent",
            event_id="rbl-noflag",
            error_code="550",
            error_message="your IP 1.2.3.4 is in RBL ... spamcop ...",
        )
        self.assertEqual(self._post(payload), 200)

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.email_invalid)

    @patch("notifications.services.send_email", return_value=True)
    def test_rbl_permanent_fail_creates_alert_with_honest_reason(
        self, mock_send: MagicMock
    ) -> None:
        """Bij een RBL-bounce krijgt de bakker WEL een alert, met de eerlijke
        "verzendprobleem aan onze kant"-tekst (niet 'Mailbox bestaat niet').
        """
        payload = _make_payload(
            event="failed",
            severity="permanent",
            event_id="rbl-alert",
            error_code="550",
            error_message="message blocked due to spamhaus",
        )
        self.assertEqual(self._post(payload), 200)

        alert = Alert.objects.filter(tenant=self.tenant, alert_type="email_hard_bounce").first()
        self.assertIsNotNone(alert)
        assert alert is not None  # type-narrow voor mypy
        self.assertIn("verzendprobleem aan onze kant", alert.message)

    @patch("notifications.services.send_email", return_value=True)
    def test_unknown_permanent_fail_does_not_flag_customer(self, mock_send: MagicMock) -> None:
        """Misbruikscenario: lege/onbekende permanent_fail mag NIET flaggen.

        Alleen ADRES_ONGELDIG flagt; classify_bounce levert ONBEKEND voor
        lege code + lege message.
        """
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

        payload = _make_payload(
            event="failed",
            severity="permanent",
            event_id="unknown-noflag",
            error_code="",
            error_message="",
        )
        self.assertEqual(self._post(payload), 200)

        self.customer.refresh_from_db()
        self.assertFalse(self.customer.email_invalid)

    @patch("notifications.services.send_email", return_value=True)
    def test_spam_complaint_creates_alert_with_action_plan(self, mock_send: MagicMock) -> None:
        """complained maakt alert met 4-stappen actieplan in het bericht."""
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

        payload = _make_payload(
            event="complained",
            severity="",
            event_id="spam-1",
        )
        self.assertEqual(self._post(payload), 200)

        alert = Alert.objects.get(tenant=self.tenant, alert_type="email_spam_complaint")
        self.assertIn("Wat je moet doen", alert.message)
        self.assertIn("spam", alert.message.lower())

    @patch("notifications.services.send_email", return_value=True)
    def test_spam_complaint_alert_includes_phone_number(self, mock_send: MagicMock) -> None:
        """Spam alert bevat telefoonnummer als klant die heeft."""
        self.customer.email = "klant@example.com"
        self.customer.phone = "06-12345678"
        self.customer.save(update_fields=["email", "phone"])

        payload = _make_payload(event="complained", severity="", event_id="spam-phone")
        self._post(payload)

        alert = Alert.objects.get(tenant=self.tenant, alert_type="email_spam_complaint")
        self.assertIn("06-12345678", alert.message)

    @patch("notifications.services.send_email", return_value=True)
    def test_spam_complaint_alert_without_phone(self, mock_send: MagicMock) -> None:
        """Spam alert zonder telefoon zegt 'Neem contact op (niet via email)'."""
        self.customer.email = "klant@example.com"
        self.customer.phone = ""
        self.customer.save(update_fields=["email", "phone"])

        payload = _make_payload(event="complained", severity="", event_id="spam-nophone")
        self._post(payload)

        alert = Alert.objects.get(tenant=self.tenant, alert_type="email_spam_complaint")
        self.assertIn("niet via email", alert.message)

    def test_delivered_creates_log_no_alert(self) -> None:
        """delivered event maakt log aan maar geen alert."""
        payload = _make_payload(event="delivered", severity="", event_id="del-1")
        self.assertEqual(self._post(payload), 200)

        self.assertTrue(EmailDeliveryLog.objects.filter(mailgun_event_id="del-1").exists())
        self.assertFalse(Alert.objects.filter(tenant=self.tenant).exists())

    @patch("notifications.services.send_email", return_value=True)
    def test_idempotency_duplicate_event_ignored(self, mock_send: MagicMock) -> None:
        """Tweede POST met zelfde event_id geeft 200, maakt geen nieuw log."""
        payload = _make_payload(event_id="dup-1")
        self.assertEqual(self._post(payload), 200)
        self.assertEqual(EmailDeliveryLog.objects.filter(mailgun_event_id="dup-1").count(), 1)

        # Second POST with different token in signature (but same event_id)
        payload["signature"] = _make_signature(token="different-token")
        self.assertEqual(self._post(payload), 200)
        self.assertEqual(EmailDeliveryLog.objects.filter(mailgun_event_id="dup-1").count(), 1)

    def test_unknown_tenant_returns_200(self) -> None:
        """Onbekende tenant geeft 200 (geen retry) en warning log."""
        payload = _make_payload(
            event_id="no-tenant",
            tenant_id="99999",
            sender="noreply@unknown.example.com",
        )
        self.assertEqual(self._post(payload), 200)
        self.assertFalse(EmailDeliveryLog.objects.filter(mailgun_event_id="no-tenant").exists())

    @patch("notifications.services.send_email", return_value=True)
    def test_tenant_resolved_from_user_variables(self, mock_send: MagicMock) -> None:
        """Tenant wordt gevonden via tenant_id in X-Mailgun-Variables."""
        payload = _make_payload(
            event="delivered",
            event_id="uv-tenant",
            tenant_id=str(self.tenant.pk),
        )
        self.assertEqual(self._post(payload), 200)
        log = EmailDeliveryLog.objects.get(mailgun_event_id="uv-tenant")
        self.assertEqual(log.tenant_id, self.tenant.pk)

    def test_tenant_resolved_from_sender_domain_fallback(self) -> None:
        """Tenant wordt gevonden via sender domain als custom variables ontbreken."""
        self.tenant.mailgun_domain = "mg.koekenhuis.example"
        self.tenant.save(update_fields=["mailgun_domain"])

        payload = _make_payload(
            event="delivered",
            event_id="domain-fallback",
            tenant_id="",  # no user variable
            sender="noreply@mg.koekenhuis.example",
        )
        self.assertEqual(self._post(payload), 200)
        log = EmailDeliveryLog.objects.get(mailgun_event_id="domain-fallback")
        self.assertEqual(log.tenant_id, self.tenant.pk)


# ---------------------------------------------------------------------------
# Alert context
# ---------------------------------------------------------------------------


@override_settings(MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
class MailgunWebhookAlertContextTests(MadeFlowTestCase):
    """Alert berichten bevatten juiste context."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = ""
        self.tenant.notification_preference = "inbox"
        self.tenant.domain = "koekenhuis.example"
        self.tenant.save(update_fields=["notification_email", "notification_preference", "domain"])

        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status="processing",
            fulfilment_type="pickup",
        )

    def _make_log(self, **kwargs: object) -> EmailDeliveryLog:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "event_type": EmailDeliveryLog.EventType.PERMANENT_FAIL,
            "recipient_email": "klant@example.com",
            "sender_domain": "mg.koekenhuis.example",
            "email_type": "order_confirmation",
            "mailgun_event_id": f"ctx-{EmailDeliveryLog.objects.count() + 1}",
            "error_code": "550",
            "error_message": "mailbox does not exist",
        }
        defaults.update(kwargs)
        return EmailDeliveryLog.objects.create(**defaults)

    def test_alert_includes_order_number(self) -> None:
        """Alert titel bevat het zichtbare ordernummer als order_id meegegeven."""
        log = self._make_log(order_id=self.order.pk)
        create_bounce_alert(log)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="email_hard_bounce")
        self.assertIn(self.order.order_number, alert.title)

    def test_alert_includes_invoice_number(self) -> None:
        """Alert titel bevat factuurnummer als invoice_id meegegeven."""
        log = self._make_log(invoice_id=42)
        create_bounce_alert(log)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="email_hard_bounce")
        self.assertIn("42", alert.title)

    def test_alert_links_to_order(self) -> None:
        """Bounce alert linkt naar order detail pagina."""
        log = self._make_log(order_id=self.order.pk)
        create_bounce_alert(log)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="email_hard_bounce")
        self.assertIn(f"/orders/{self.order.pk}/", alert.link)

    def test_alert_links_to_customer_for_spam(self) -> None:
        """Spam alert linkt naar klant detail pagina."""
        self.customer.email = "klant@example.com"
        self.customer.save(update_fields=["email"])

        log = self._make_log(event_type=EmailDeliveryLog.EventType.COMPLAINED)
        create_spam_complaint_alert(log)
        alert = Alert.objects.get(tenant=self.tenant, alert_type="email_spam_complaint")
        self.assertIn(f"/customers/{self.customer.pk}/", alert.link)


# Reden-vertaling wordt nu volledig gedekt door tests/test_bounce_classification.py
# (Laag 1, classify_bounce). De oude _translate_bounce_reason is verwijderd.


# ---------------------------------------------------------------------------
# Deduplication
# ---------------------------------------------------------------------------


@override_settings(MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
class MailgunWebhookDeduplicationTests(MadeFlowTestCase):
    """Deduplicatie via related_object_type + related_object_id."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = ""
        self.tenant.notification_preference = "inbox"
        self.tenant.save(update_fields=["notification_email", "notification_preference"])

    def _make_log(self, **kwargs: object) -> EmailDeliveryLog:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "event_type": EmailDeliveryLog.EventType.PERMANENT_FAIL,
            "recipient_email": "klant@example.com",
            "sender_domain": "mg.koekenhuis.example",
            "email_type": "order_confirmation",
            "mailgun_event_id": f"dedup-{EmailDeliveryLog.objects.count() + 1}",
            "error_code": "550",
            "error_message": "",
        }
        defaults.update(kwargs)
        return EmailDeliveryLog.objects.create(**defaults)

    def test_same_recipient_same_type_deduplicates(self) -> None:
        """Tweede bounce voor zelfde recipient+email_type maakt geen nieuw alert."""
        log1 = self._make_log()
        log2 = self._make_log(mailgun_event_id="dedup-extra")
        create_bounce_alert(log1)
        create_bounce_alert(log2)
        count = Alert.objects.filter(tenant=self.tenant, alert_type="email_hard_bounce").count()
        self.assertEqual(count, 1)

    def test_same_recipient_different_type_creates_new(self) -> None:
        """Bounce op ander email_type voor zelfde recipient maakt wel nieuw alert."""
        log1 = self._make_log(email_type="order_confirmation")
        log2 = self._make_log(email_type="payment_reminder", mailgun_event_id="dedup-diff")
        create_bounce_alert(log1)
        create_bounce_alert(log2)
        count = Alert.objects.filter(tenant=self.tenant, alert_type="email_hard_bounce").count()
        self.assertEqual(count, 2)

    def test_read_alert_allows_new_alert(self) -> None:
        """Na markeren als gelezen mag er weer een nieuw alert komen."""
        log1 = self._make_log()
        create_bounce_alert(log1)
        Alert.objects.filter(tenant=self.tenant).update(is_read=True)

        log2 = self._make_log(mailgun_event_id="dedup-after-read")
        create_bounce_alert(log2)
        count = Alert.objects.filter(tenant=self.tenant, alert_type="email_hard_bounce").count()
        self.assertEqual(count, 2)


# ---------------------------------------------------------------------------
# Customer email invalid
# ---------------------------------------------------------------------------


class CustomerEmailInvalidTests(MadeFlowTestCase):
    """Email invalid flagging en reset."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = ""
        self.tenant.notification_preference = "inbox"
        self.tenant.save(update_fields=["notification_email", "notification_preference"])

    def _make_log(self, **kwargs: object) -> EmailDeliveryLog:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "event_type": EmailDeliveryLog.EventType.PERMANENT_FAIL,
            "recipient_email": self.customer.email,
            "sender_domain": "mg.koekenhuis.example",
            "email_type": "order_confirmation",
            "mailgun_event_id": f"inv-{EmailDeliveryLog.objects.count() + 1}",
            "error_code": "550",
            "error_message": "",
        }
        defaults.update(kwargs)
        return EmailDeliveryLog.objects.create(**defaults)

    def test_hard_bounce_sets_email_invalid(self) -> None:
        """Hard bounce (550, leeg msg) classificeert als ADRES_ONGELDIG en flagt."""
        log = self._make_log()
        create_bounce_alert(log)
        self.customer.refresh_from_db()
        self.assertTrue(self.customer.email_invalid)
        self.assertEqual(
            self.customer.email_invalid_reason,
            "Het e-mailadres bestaat niet of is ongeldig.",
        )
        self.assertIsNotNone(self.customer.email_invalid_at)

    @patch("notifications.provider_suppression.remove_from_suppression_list", return_value=True)
    def test_email_change_resets_invalid_flag(self, mock_supp: MagicMock) -> None:
        """Email wijzigen in formulier reset email_invalid naar False."""
        self.customer.email_invalid = True
        self.customer.email_invalid_reason = "Mailbox bestaat niet"
        self.customer.email_invalid_at = timezone.now()
        self.customer.save()

        self.client.post(
            reverse("customers:customer_edit", args=[self.customer.pk]),
            {
                "name": self.customer.name,
                "email": "nieuw@example.com",
                "phone": "",
            },
        )
        self.customer.refresh_from_db()
        self.assertFalse(self.customer.email_invalid)
        self.assertEqual(self.customer.email_invalid_reason, "")

    @patch("notifications.provider_suppression.remove_from_suppression_list", return_value=True)
    def test_email_change_calls_suppression_api(self, mock_supp: MagicMock) -> None:
        """Email wijzigen roept Mailgun suppression API aan (mock)."""
        old_email = self.customer.email
        self.customer.email_invalid = True
        self.customer.save(update_fields=["email_invalid"])

        self.client.post(
            reverse("customers:customer_edit", args=[self.customer.pk]),
            {
                "name": self.customer.name,
                "email": "changed@example.com",
                "phone": "",
            },
        )
        mock_supp.assert_called_once_with(self.tenant, old_email)

    @patch(
        "notifications.provider_suppression.remove_from_suppression_list",
        return_value=False,
    )
    def test_suppression_api_failure_does_not_block_save(self, mock_supp: MagicMock) -> None:
        """Suppression API failure (returns False) blokkeert het opslaan niet."""
        self.customer.email_invalid = True
        self.customer.save(update_fields=["email_invalid"])

        resp = self.client.post(
            reverse("customers:customer_edit", args=[self.customer.pk]),
            {
                "name": self.customer.name,
                "email": "fallback@example.com",
                "phone": "",
            },
        )
        # Should redirect (302) on success, not 500
        self.assertIn(resp.status_code, [200, 302])
        self.customer.refresh_from_db()
        self.assertEqual(self.customer.email, "fallback@example.com")


# ---------------------------------------------------------------------------
# EmailDeliveryLog
# ---------------------------------------------------------------------------


class EmailDeliveryLogTests(MadeFlowTestCase):
    """Delivery logging en queries."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status="processing",
            fulfilment_type="pickup",
        )

    def test_delivered_event_logged(self) -> None:
        """Delivered event maakt EmailDeliveryLog record."""
        log = EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.koekenhuis.example",
            email_type="order_confirmation",
            order_id=self.order.pk,
            mailgun_event_id="log-del",
        )
        self.assertEqual(log.event_type, EmailDeliveryLog.EventType.DELIVERED)

    def test_delivery_status_for_order(self) -> None:
        """get_delivery_status_for_order retourneert correcte lijst."""
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.koekenhuis.example",
            email_type="order_confirmation",
            order_id=self.order.pk,
            mailgun_event_id="status-del",
        )
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
            recipient_email="klant@example.com",
            sender_domain="mg.koekenhuis.example",
            email_type="payment_reminder",
            order_id=self.order.pk,
            mailgun_event_id="status-fail",
            error_code="550",
            error_message="mailbox does not exist",
        )
        result = get_delivery_status_for_order(self.order.pk)
        self.assertEqual(len(result), 2)
        self.assertTrue(result[0]["is_delivered"])
        self.assertTrue(result[1]["is_failure"])

    def test_delivery_status_empty_for_unknown_order(self) -> None:
        """Onbekend order_id retourneert lege lijst."""
        result = get_delivery_status_for_order(99999)
        self.assertEqual(result, [])

    def test_delivery_status_resend_kind(self) -> None:
        """resend_kind kiest het juiste pad; niet-resendable types krijgen None."""
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.koekenhuis.example",
            email_type="order_confirmation",
            order_id=self.order.pk,
            mailgun_event_id="rk-order",
        )
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.TEMPORARY_FAIL,
            recipient_email="klant@example.com",
            sender_domain="mg.koekenhuis.example",
            email_type="invoice",
            order_id=self.order.pk,
            invoice_id=4242,
            mailgun_event_id="rk-invoice",
            error_code="SoftBounce",
        )
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.koekenhuis.example",
            email_type="baking_reminder",
            order_id=self.order.pk,
            mailgun_event_id="rk-none",
        )
        by_type = {
            row["email_type_key"]: row for row in get_delivery_status_for_order(self.order.pk)
        }

        self.assertEqual(by_type["order_confirmation"]["resend_kind"], "order")
        self.assertEqual(by_type["invoice"]["resend_kind"], "invoice")
        self.assertEqual(by_type["invoice"]["invoice_id"], 4242)
        # baking_reminder is niet resendable -> geen knop (geen dode 400-knop meer).
        self.assertIsNone(by_type["baking_reminder"]["resend_kind"])

    def test_delivery_status_invoice_without_invoice_id_not_resendable(self) -> None:
        """Een factuur-rij zonder invoice_id kan niet geforceerd worden (fail-closed)."""
        EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email="klant@example.com",
            sender_domain="mg.koekenhuis.example",
            email_type="invoice",
            order_id=self.order.pk,
            invoice_id=None,
            mailgun_event_id="rk-invoice-noid",
        )
        [row] = get_delivery_status_for_order(self.order.pk)
        self.assertIsNone(row["resend_kind"])


# ---------------------------------------------------------------------------
# Custom variables
# ---------------------------------------------------------------------------


class CustomVariablesTests(MadeFlowTestCase):
    """X-Mailgun-Variables meegegeven bij verzending."""

    def setUp(self) -> None:
        super().setUp()
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status="processing",
            fulfilment_type="pickup",
        )

    @patch("notifications.services.render_to_string", return_value="<html>ok</html>")
    @patch("notifications.services.EmailMultiAlternatives")
    def test_send_email_includes_tracking_metadata(
        self, mock_cls: MagicMock, mock_render: MagicMock
    ) -> None:
        """send_email zet provider-agnostische tracking-metadata + tags."""
        from notifications.services import send_email

        mock_cls.return_value.send.return_value = 1
        mock_cls.return_value.extra_headers = {}

        send_email(
            template_name="emails/baker_new_order.html",
            context={"subject": "Test"},
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="order_confirmation",
            order_id=self.order.pk,
        )
        self.assertIn("tenant_id", mock_cls.return_value.metadata)
        self.assertEqual(mock_cls.return_value.tags, ["order_confirmation"])

    @patch("notifications.services.render_to_string", return_value="<html>ok</html>")
    @patch("notifications.services.EmailMultiAlternatives")
    def test_metadata_contains_tenant_id(self, mock_cls: MagicMock, mock_render: MagicMock) -> None:
        """Metadata bevat tenant_id (als string)."""
        from notifications.services import send_email

        mock_cls.return_value.send.return_value = 1
        mock_cls.return_value.extra_headers = {}

        send_email(
            template_name="emails/baker_new_order.html",
            context={"subject": "Test"},
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="order_confirmation",
        )
        self.assertEqual(mock_cls.return_value.metadata["tenant_id"], str(self.tenant.pk))

    @patch("notifications.services.render_to_string", return_value="<html>ok</html>")
    @patch("notifications.services.EmailMultiAlternatives")
    def test_metadata_contains_email_type(
        self, mock_cls: MagicMock, mock_render: MagicMock
    ) -> None:
        """Metadata bevat email_type."""
        from notifications.services import send_email

        mock_cls.return_value.send.return_value = 1
        mock_cls.return_value.extra_headers = {}

        send_email(
            template_name="emails/baker_new_order.html",
            context={"subject": "Test"},
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="order_confirmation",
        )
        self.assertEqual(mock_cls.return_value.metadata["email_type"], "order_confirmation")

    @patch("notifications.services.render_to_string", return_value="<html>ok</html>")
    @patch("notifications.services.EmailMultiAlternatives")
    def test_metadata_contains_order_id(self, mock_cls: MagicMock, mock_render: MagicMock) -> None:
        """Metadata bevat order_id (als string) als meegegeven."""
        from notifications.services import send_email

        mock_cls.return_value.send.return_value = 1
        mock_cls.return_value.extra_headers = {}

        send_email(
            template_name="emails/baker_new_order.html",
            context={"subject": "Test"},
            recipient_email="test@example.com",
            tenant=self.tenant,
            email_type="order_confirmation",
            order_id=self.order.pk,
        )
        self.assertEqual(mock_cls.return_value.metadata["order_id"], str(self.order.pk))


# ---------------------------------------------------------------------------
# Baker push notification
# ---------------------------------------------------------------------------


@override_settings(MAILGUN_WEBHOOK_SIGNING_KEY=SIGNING_KEY)
class BakerPushNotificationTests(MadeFlowTestCase):
    """Push-email naar bakker bij high-urgency failures."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_email = "bakker@koekenhuis.example"
        self.tenant.notification_preference = "both"
        self.tenant.domain = "koekenhuis.example"
        self.tenant.save(update_fields=["notification_email", "notification_preference", "domain"])
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            order_date=timezone.now(),
            total=Decimal("10.00"),
            status="processing",
            fulfilment_type="pickup",
        )

    def _make_log(self, **kwargs: object) -> EmailDeliveryLog:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "event_type": EmailDeliveryLog.EventType.PERMANENT_FAIL,
            "recipient_email": "klant@example.com",
            "sender_domain": "mg.koekenhuis.example",
            "email_type": "order_confirmation",
            "order_id": self.order.pk,
            "mailgun_event_id": f"baker-{EmailDeliveryLog.objects.count() + 1}",
            "error_code": "550",
            "error_message": "",
        }
        defaults.update(kwargs)
        return EmailDeliveryLog.objects.create(**defaults)

    @patch("notifications.services.send_email", return_value=True)
    def test_high_urgency_bounce_sends_baker_email(self, mock_send: MagicMock) -> None:
        """Hard bounce op bestelbevestiging stuurt email naar bakker."""
        log = self._make_log(email_type="order_confirmation")
        create_bounce_alert(log)
        mock_send.assert_called_once()
        call_kwargs = mock_send.call_args[1]
        self.assertEqual(call_kwargs["recipient_email"], "bakker@koekenhuis.example")
        self.assertEqual(call_kwargs["template_name"], "emails/baker_email_bounce.html")

    @patch("notifications.services.send_email", return_value=True)
    def test_low_urgency_bounce_no_baker_email(self, mock_send: MagicMock) -> None:
        """Bounce op review-request stuurt GEEN bakker-email."""
        log = self._make_log(email_type="review_rating")
        create_bounce_alert(log)
        mock_send.assert_not_called()

    @patch("notifications.services.send_email", return_value=True)
    def test_medium_urgency_bounce_no_baker_email(self, mock_send: MagicMock) -> None:
        """Bounce op welkomstmail stuurt GEEN bakker-email."""
        log = self._make_log(email_type="account_welcome")
        create_bounce_alert(log)
        mock_send.assert_not_called()

    @patch("notifications.services.send_email", return_value=True)
    def test_spam_complaint_sends_baker_email(self, mock_send: MagicMock) -> None:
        """Spam complaint stuurt altijd bakker-email."""
        log = self._make_log(event_type=EmailDeliveryLog.EventType.COMPLAINED)
        create_spam_complaint_alert(log)
        mock_send.assert_called_once()
        call_kwargs = mock_send.call_args[1]
        self.assertIn("Spam melding", call_kwargs["subject"])

    @patch("notifications.services.send_email", return_value=True)
    def test_notification_preference_inbox_no_email(self, mock_send: MagicMock) -> None:
        """notification_preference='inbox' blokkeert bakker-email."""
        self.tenant.notification_preference = "inbox"
        self.tenant.save(update_fields=["notification_preference"])

        log = self._make_log()
        create_bounce_alert(log)
        mock_send.assert_not_called()

    @patch("notifications.services.send_email", return_value=True)
    def test_notification_preference_both_sends_email(self, mock_send: MagicMock) -> None:
        """notification_preference='both' stuurt wel bakker-email."""
        log = self._make_log()
        create_bounce_alert(log)
        mock_send.assert_called_once()

    @patch("notifications.services.send_email", return_value=True)
    def test_no_notification_email_configured_no_send(self, mock_send: MagicMock) -> None:
        """Geen notification_email = geen email, geen error."""
        self.tenant.notification_email = ""
        self.tenant.save(update_fields=["notification_email"])

        log = self._make_log()
        create_bounce_alert(log)
        mock_send.assert_not_called()

    @patch("notifications.services.send_email", return_value=True)
    def test_baker_email_contains_order_number(self, mock_send: MagicMock) -> None:
        """Bakker-email onderwerp bevat ordernummer."""
        log = self._make_log()
        create_bounce_alert(log)
        call_kwargs = mock_send.call_args[1]
        self.assertIn(self.order.order_number, call_kwargs["subject"])

    @patch("notifications.services.send_email", return_value=True)
    def test_baker_email_contains_reason_in_dutch(self, mock_send: MagicMock) -> None:
        """Bakker-email body bevat de Nederlandse classifier-reden."""
        log = self._make_log(error_code="550")
        create_bounce_alert(log)
        call_kwargs = mock_send.call_args[1]
        ctx = call_kwargs["context"]
        self.assertEqual(ctx["reason"], "Het e-mailadres bestaat niet of is ongeldig.")

    @patch("notifications.services.send_email", return_value=True)
    def test_baker_email_contains_backoffice_link(self, mock_send: MagicMock) -> None:
        """Bakker-email bevat link naar backoffice."""
        log = self._make_log()
        create_bounce_alert(log)
        call_kwargs = mock_send.call_args[1]
        ctx = call_kwargs["context"]
        self.assertIn(f"/orders/{self.order.pk}/", ctx["cta_url"])
        self.assertIn("backoffice", ctx["cta_url"])

    @patch("notifications.services.send_email", return_value=True)
    def test_spam_complaint_email_has_different_subject(self, mock_send: MagicMock) -> None:
        """Spam-email heeft ander onderwerp dan bounce-email."""
        log = self._make_log(event_type=EmailDeliveryLog.EventType.COMPLAINED)
        create_spam_complaint_alert(log)
        call_kwargs = mock_send.call_args[1]
        self.assertIn("Spam melding", call_kwargs["subject"])
        self.assertNotIn("niet bezorgd", call_kwargs["subject"])

    @patch(
        "notifications.services.send_email",
        side_effect=Exception("SMTP down"),
    )
    def test_push_email_failure_does_not_block_alert(self, mock_send: MagicMock) -> None:
        """Als push-email faalt, wordt de alert toch aangemaakt."""
        log = self._make_log()
        create_bounce_alert(log)
        self.assertTrue(
            Alert.objects.filter(tenant=self.tenant, alert_type="email_hard_bounce").exists()
        )
