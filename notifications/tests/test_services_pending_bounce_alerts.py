"""Een tijdelijke bounce die alsnog bezorgd wordt, mag geen alarm opleveren.

Nagebouwd naar bestelling 20942 (20 t/m 24 aug 2026): vier mails naar een
hotmail-adres kregen elk zowel een SoftBounce als een Delivery, seconden uit
elkaar. De bakker kreeg vier keer "Email niet bezorgd" over post die gewoon was
aangekomen. De volgorde van de twee events wisselde: een keer kwam de weigering
eerst, drie keer de bezorging.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import MagicMock, patch

from django.utils import timezone

from alerts.models import Alert
from core.test_base import MadeFlowTestCase
from notifications.delivery_events import record_delivery_event
from notifications.models import EmailDeliveryLog
from notifications.services.pending_bounce_alerts import (
    CONFIRM_AFTER,
    confirm_due_alerts,
    due_pending_alerts,
    suppress_pending_alerts_for_delivery,
)

RECIPIENT = "geesjev@example.com"
MESSAGE_ID = "pm-msg-20942"


@patch("notifications.services.send_email", return_value=True)
class PendingBounceAlertTests(MadeFlowTestCase):
    def _bounce(self, event_id: str = "b-1", message_id: str = MESSAGE_ID) -> None:
        record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.TEMPORARY_FAIL,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="ready_for_pickup",
            order_id=20942,
            provider_event_id=event_id,
            provider_message_id=message_id,
            error_code="SoftBounce",
            error_message="Unable to temporarily deliver message (i.e. mailbox full, ...).",
            mta_response="smtp; 451 4.7.500 Server busy, try again later",
            severity="temporary",
        )

    def _delivery(self, event_id: str = "d-1", message_id: str = MESSAGE_ID) -> None:
        record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="ready_for_pickup",
            order_id=20942,
            provider_event_id=event_id,
            provider_message_id=message_id,
        )

    def _states(self) -> list[str]:
        return list(
            EmailDeliveryLog.objects.filter(
                event_type=EmailDeliveryLog.EventType.TEMPORARY_FAIL
            ).values_list("alert_state", flat=True)
        )

    def _alerts(self) -> int:
        return Alert.objects.filter(tenant=self.tenant, related_object_type="email").count()

    def test_weigering_daarna_bezorging_levert_geen_melding_op(self, _send: MagicMock) -> None:
        self._bounce()
        self.assertEqual(self._states(), [EmailDeliveryLog.AlertState.PENDING])
        self._delivery()
        self.assertEqual(self._states(), [EmailDeliveryLog.AlertState.SUPPRESSED])
        self.assertEqual(self._alerts(), 0)

    def test_bezorging_daarna_weigering_levert_ook_geen_melding_op(self, _send: MagicMock) -> None:
        # Drie van de vier keer kwam de bezorging als eerste binnen.
        self._delivery()
        self._bounce()
        self.assertEqual(self._states(), [EmailDeliveryLog.AlertState.SUPPRESSED])
        self.assertEqual(self._alerts(), 0)

    def test_onderdrukte_bounce_wordt_ook_door_de_sweep_niet_gemeld(self, _send: MagicMock) -> None:
        self._bounce()
        self._delivery()
        self._age_out()
        self.assertEqual(confirm_due_alerts(), 0)
        self.assertEqual(self._alerts(), 0)

    def test_zonder_bezorging_meldt_de_sweep_alsnog(self, _send: MagicMock) -> None:
        self._bounce()
        self._age_out()
        self.assertEqual(confirm_due_alerts(), 1)
        self.assertEqual(self._alerts(), 1)
        self.assertEqual(self._states(), [EmailDeliveryLog.AlertState.ALERTED])

    def test_binnen_het_venster_meldt_de_sweep_nog_niet(self, _send: MagicMock) -> None:
        self._bounce()
        self.assertEqual(confirm_due_alerts(), 0)
        self.assertEqual(self._alerts(), 0)

    def test_bezorging_van_een_andere_mail_onderdrukt_niets(self, _send: MagicMock) -> None:
        self._bounce()
        self._delivery(event_id="d-ander", message_id="pm-msg-heel-iets-anders")
        self.assertEqual(self._states(), [EmailDeliveryLog.AlertState.PENDING])

    def test_harde_bounce_meldt_wel_direct(self, _send: MagicMock) -> None:
        # Een onbestaand adres komt nooit alsnog aan: niets om op te wachten.
        record_delivery_event(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.PERMANENT_FAIL,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="ready_for_pickup",
            order_id=20942,
            provider_event_id="hard-1",
            provider_message_id="pm-msg-hard",
            error_code="HardBounce",
            error_message="The server was unable to deliver your message.",
            mta_response="smtp; 550 5.1.1 User unknown",
            severity="permanent",
        )
        self.assertEqual(self._alerts(), 1)
        log = EmailDeliveryLog.objects.get(provider_event_id="hard-1")
        self.assertEqual(log.alert_state, EmailDeliveryLog.AlertState.ALERTED)

    def _age_out(self) -> None:
        EmailDeliveryLog.objects.filter(
            event_type=EmailDeliveryLog.EventType.TEMPORARY_FAIL
        ).update(created_at=timezone.now() - CONFIRM_AFTER - timedelta(minutes=1))

    def test_suppress_pending_alerts_for_delivery_direct(self, _send: MagicMock) -> None:
        """Directe aanroep: de bezorging trekt de wachtende weigering in."""
        self._bounce()
        delivery = EmailDeliveryLog.objects.create(
            tenant=self.tenant,
            event_type=EmailDeliveryLog.EventType.DELIVERED,
            recipient_email=RECIPIENT,
            sender_domain="mg.x.nl",
            email_type="ready_for_pickup",
            order_id=20942,
            provider_message_id=MESSAGE_ID,
        )
        self.assertEqual(suppress_pending_alerts_for_delivery(delivery), 1)
        # Idempotent: een tweede bezorging raakt geen rijen meer.
        self.assertEqual(suppress_pending_alerts_for_delivery(delivery), 0)

    def test_due_pending_alerts_kijkt_naar_het_venster(self, _send: MagicMock) -> None:
        """Directe aanroep: pas buiten het venster telt een rij als opeisbaar."""
        self._bounce()
        self.assertEqual(due_pending_alerts().count(), 0)
        self._age_out()
        self.assertEqual(due_pending_alerts().count(), 1)
