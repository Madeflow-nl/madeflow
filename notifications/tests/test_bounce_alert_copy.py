"""Tests voor de bounce-alert-copy per retry-staat (COMMIT_8).

Zolang er een actieve ``SCHEDULED``-retry is, toont de alert de geruststellende
"we proberen automatisch opnieuw"-variant (geen bel-advies). Bij een uitgeputte
of afwezige retry valt de tekst terug op de eerlijke classificatie-reden (die bij
een sender-block om telefonisch contact vraagt).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from notifications.models import BounceRetry, EmailDeliveryLog
from notifications.webhook_service import create_bounce_alert

RBL_MESSAGE = "your IP 1.2.3.4 is in RBL ... spamcop ..."
RECIPIENT = "klant@example.com"


@patch("notifications.services.send_email", return_value=True)
class BounceAlertCopyTests(MadeFlowTestCase):
    def _make_log(self, **kwargs: object) -> EmailDeliveryLog:
        defaults: dict[str, object] = {
            "tenant": self.tenant,
            "event_type": EmailDeliveryLog.EventType.PERMANENT_FAIL,
            "recipient_email": RECIPIENT,
            "sender_domain": "mg.x.nl",
            "email_type": "order_confirmation",
            "order_id": 42,
            "mailgun_event_id": "evt-copy",
            "error_code": "550",
            "error_message": RBL_MESSAGE,
        }
        defaults.update(kwargs)
        return EmailDeliveryLog.objects.create(**defaults)

    def _alert_message(self) -> str:
        alert = Alert.objects.filter(tenant=self.tenant, related_object_type="email").latest("id")
        return str(alert.message)

    def test_active_retry_shows_auto_retry_copy(self, _send: MagicMock) -> None:
        create_bounce_alert(self._make_log(mailgun_event_id="rbl-copy-1"))

        # Eerste bounce -> retry gepland (poging 1 van 2) -> geruststellende copy.
        self.assertEqual(BounceRetry.objects.get().status, BounceRetry.Status.SCHEDULED)
        message = self._alert_message()
        self.assertIn("automatisch opnieuw", message)
        self.assertIn("poging 1 van 2", message)
        self.assertNotIn("telefonisch", message)

    def test_exhausted_retry_falls_back_to_call_copy(self, _send: MagicMock) -> None:
        # Forceer een uitgeputte retry voor dit subject.
        BounceRetry.objects.create(
            tenant=self.tenant,
            mail_type="order_confirmation",
            recipient=RECIPIENT,
            context_ids={"order_id": 42},
            retry_key=f"{self.tenant.pk}:order_confirmation:42",
            attempts=2,
            status=BounceRetry.Status.EXHAUSTED,
        )
        create_bounce_alert(self._make_log(mailgun_event_id="rbl-copy-exh"))

        message = self._alert_message()
        self.assertIn("telefonisch", message)
        self.assertNotIn("automatisch opnieuw", message)

    def test_address_invalid_uses_call_copy(self, _send: MagicMock) -> None:
        # Echte adres-ongeldig-bounce: geen retry, eerlijke reden-tekst.
        create_bounce_alert(
            self._make_log(
                mailgun_event_id="addr-copy",
                error_message="mailbox does not exist; no such user",
            )
        )
        self.assertEqual(BounceRetry.objects.count(), 0)
        self.assertNotIn("automatisch opnieuw", self._alert_message())

    def test_repeat_bounce_advances_retry_despite_unread_alert(self, _send: MagicMock) -> None:
        # Regressie: een herhaalde bounce moet de poging-teller ophogen, ook al is
        # de eerste alert nog ongelezen (dedup mag de retry niet blokkeren).
        create_bounce_alert(self._make_log(mailgun_event_id="rbl-rep-1"))
        self.assertEqual(BounceRetry.objects.get().attempts, 1)

        create_bounce_alert(self._make_log(mailgun_event_id="rbl-rep-2"))
        self.assertEqual(BounceRetry.objects.get().attempts, 2)
        # Dedup hield het bij één alert.
        self.assertEqual(
            Alert.objects.filter(tenant=self.tenant, related_object_type="email").count(), 1
        )
