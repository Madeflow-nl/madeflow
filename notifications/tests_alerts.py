"""Tests voor provider-alerts uit de email-queue.

Alerts worden alleen verstuurd bij Mailgun infra/config-issues, niet bij
tenant-data-issues (400/422). Throttle van 1u per HTTP-status voorkomt
mail-storm bij langdurige outages.
"""

from __future__ import annotations

from unittest.mock import patch

import fakeredis
from django.test import SimpleTestCase, override_settings

from notifications.email_queue import alerts


class IsProviderAlertWorthyTests(SimpleTestCase):
    def test_401_is_alert_worthy(self) -> None:
        # Auth-fail = config-issue.
        self.assertTrue(alerts.is_provider_alert_worthy(401))

    def test_403_is_alert_worthy(self) -> None:
        self.assertTrue(alerts.is_provider_alert_worthy(403))

    def test_404_is_alert_worthy(self) -> None:
        # Domain-not-found = config-issue.
        self.assertTrue(alerts.is_provider_alert_worthy(404))

    def test_500_is_alert_worthy(self) -> None:
        # Server-error = provider outage.
        self.assertTrue(alerts.is_provider_alert_worthy(500))

    def test_503_is_alert_worthy(self) -> None:
        self.assertTrue(alerts.is_provider_alert_worthy(503))

    def test_400_is_not_alert_worthy(self) -> None:
        # Bad email address = tenant's data problem.
        self.assertFalse(alerts.is_provider_alert_worthy(400))

    def test_422_is_not_alert_worthy(self) -> None:
        # Content rejected = tenant's content problem.
        self.assertFalse(alerts.is_provider_alert_worthy(422))

    def test_none_is_not_alert_worthy(self) -> None:
        self.assertFalse(alerts.is_provider_alert_worthy(None))


@override_settings(LANDING_NOTIFY_EMAIL="admin@madeflow.nl")
class SendProviderAlertTests(SimpleTestCase):
    def setUp(self) -> None:
        self._fake = fakeredis.FakeRedis()
        patcher = patch("notifications.email_queue.alerts.get_redis", return_value=self._fake)
        patcher.start()
        self.addCleanup(patcher.stop)

    @patch("notifications.services.send_email", return_value=True)
    def test_first_call_sends_mail(self, mock_send: object) -> None:
        sent = alerts.send_provider_alert(
            status_code=401,
            tenant_id=42,
            mail_type="ready_for_pickup",
            recipient="x@example.nl",
            message="Unauthorized",
        )
        self.assertTrue(sent)
        from notifications import services as services_mod

        services_mod.send_email.assert_called_once()  # type: ignore[attr-defined]

    @patch("notifications.services.send_email", return_value=True)
    def test_second_call_within_ttl_is_throttled(self, mock_send: object) -> None:
        alerts.send_provider_alert(
            status_code=401,
            tenant_id=1,
            mail_type="x",
            recipient="a@b.nl",
            message="m",
        )
        sent_again = alerts.send_provider_alert(
            status_code=401,
            tenant_id=1,
            mail_type="x",
            recipient="a@b.nl",
            message="m",
        )
        self.assertFalse(sent_again)
        from notifications import services as services_mod

        # Slechts één keer aangeroepen.
        self.assertEqual(services_mod.send_email.call_count, 1)  # type: ignore[attr-defined]

    @patch("notifications.services.send_email", return_value=True)
    def test_different_status_codes_have_separate_throttle(self, mock_send: object) -> None:
        # 401 en 500 zijn aparte buckets.
        sent_401 = alerts.send_provider_alert(401, 1, "x", "a@b.nl", "m")
        sent_500 = alerts.send_provider_alert(500, 1, "x", "a@b.nl", "m")
        self.assertTrue(sent_401)
        self.assertTrue(sent_500)
        from notifications import services as services_mod

        self.assertEqual(services_mod.send_email.call_count, 2)  # type: ignore[attr-defined]

    @override_settings(LANDING_NOTIFY_EMAIL="")
    @patch("notifications.services.send_email", return_value=True)
    def test_no_admin_email_skips_send(self, mock_send: object) -> None:
        sent = alerts.send_provider_alert(401, 1, "x", "a@b.nl", "m")
        self.assertFalse(sent)
        from notifications import services as services_mod

        services_mod.send_email.assert_not_called()  # type: ignore[attr-defined]
