"""De bel en de pushmail hebben elk hun eigen rem.

Voorheen deelden ze er een: bestond er een ongelezen melding voor hetzelfde
adres en mailtype, dan returnde de functie en ging ook de mail naar de bakker
niet meer. Een klant die structureel onbereikbaar was gaf daardoor precies een
signaal en daarna nooit meer, tot iemand die ene melding toevallig las.

Nu: de bel dedupliceert op ongelezen (lijst kort houden), de pushmail throttlet
op tijd (blijven melden, maar hoogstens een per etmaal).
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.utils import timezone

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from notifications.models import EmailDeliveryLog
from notifications.webhook_service import PUSH_MAIL_THROTTLE, create_bounce_alert

RECIPIENT = "klant@example.com"


@patch("notifications.services.send_email", return_value=True)
class BounceAlertThrottleTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.notification_preference = "both"
        self.tenant.notification_email = "bakker@example.com"
        self.tenant.save(update_fields=["notification_preference", "notification_email"])

    def _bounce(self, event_id: str) -> EmailDeliveryLog:
        return EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="order_confirmation",
            order_id=42,
            mailgun_event_id=event_id,
            error_code="550",
            error_message="mailbox does not exist",
        )

    def _bounce_mails(self, send: MagicMock) -> list[object]:
        return [
            c for c in send.call_args_list if c.kwargs.get("email_type") == "baker_email_bounce"
        ]

    def _alerts(self) -> int:
        return Alert.objects.filter(tenant=self.tenant, related_object_type="email").count()

    def test_tweede_bounce_voegt_geen_tweede_ongelezen_melding_toe(self, send: MagicMock) -> None:
        create_bounce_alert(self._bounce("evt-1"))
        create_bounce_alert(self._bounce("evt-2"))
        self.assertEqual(self._alerts(), 1)

    def test_binnen_het_etmaal_gaat_er_maar_een_pushmail(self, send: MagicMock) -> None:
        create_bounce_alert(self._bounce("evt-1"))
        create_bounce_alert(self._bounce("evt-2"))
        self.assertEqual(len(self._bounce_mails(send)), 1)

    def test_na_het_etmaal_meldt_hij_opnieuw_ook_al_is_de_bel_ongelezen(
        self, send: MagicMock
    ) -> None:
        create_bounce_alert(self._bounce("evt-1"))
        self.assertEqual(len(self._bounce_mails(send)), 1)

        # Zet de bestaande melding buiten het throttle-venster, maar laat hem
        # ongelezen: precies de situatie die vroeger tot radiostilte leidde.
        Alert.objects.filter(tenant=self.tenant, related_object_type="email").update(
            created_at=timezone.now() - PUSH_MAIL_THROTTLE - timedelta(minutes=1)
        )
        create_bounce_alert(self._bounce("evt-3"))

        self.assertEqual(len(self._bounce_mails(send)), 2)
        # De bel blijft wel op een regel staan: die melding is nog ongelezen.
        self.assertEqual(self._alerts(), 1)

    def test_gelezen_melding_levert_weer_een_verse_belregel_op(self, send: MagicMock) -> None:
        create_bounce_alert(self._bounce("evt-1"))
        Alert.objects.filter(tenant=self.tenant, related_object_type="email").update(is_read=True)
        create_bounce_alert(self._bounce("evt-2"))
        self.assertEqual(self._alerts(), 2)
