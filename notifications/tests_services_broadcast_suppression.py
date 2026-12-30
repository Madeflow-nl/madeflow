from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock, patch

import requests
from django.test import override_settings

from core.test_base import TwoTenantTestCase
from notifications.exceptions import MailPermanent, MailTransient
from notifications.services.broadcast_suppression import (
    fetch_broadcast_suppressions,
    push_broadcast_suppression,
    schedule_broadcast_suppression,
    stream_unsubscribe_handling,
)
from notifications.tasks import sync_broadcast_suppression
from notifications.tests_services_broadcast import routes

POST = "notifications.services.broadcast_suppression.requests.post"
GET = "notifications.services.broadcast_suppression.requests.get"


def reply(status: int, body: Any) -> MagicMock:
    response = MagicMock(status_code=status)
    response.json.return_value = body
    return response


def outcome(effect: MagicMock | Exception) -> dict[str, Any]:
    if isinstance(effect, Exception):
        return {"side_effect": effect}
    return {"return_value": effect}


class BroadcastSuppressionTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        for tenant in (self.tenant, self.other_tenant):
            tenant.email_provider = "postmark"
            tenant.sender_domain = "mail.example.com"
            tenant.save()
        self.enterContext(
            override_settings(
                NEWSLETTER_BROADCAST_ROUTES=routes(self.tenant.pk),
                POSTMARK_SERVER_TOKEN="test-only",
                POSTMARK_API_URL="https://postmark.test",
            )
        )

    def test_suppress_and_delete_hit_the_tenant_broadcast_stream(self) -> None:
        ok = {"Suppressions": [{"EmailAddress": "a@example.com", "Status": "Suppressed"}]}
        with patch(POST, return_value=reply(200, ok)) as post:
            self.assertTrue(push_broadcast_suppression(self.tenant, "a@example.com", suppress=True))
        self.assertEqual(
            post.call_args.args[0], "https://postmark.test/message-streams/newsletter/suppressions"
        )
        self.assertEqual(
            post.call_args.kwargs["json"], {"Suppressions": [{"EmailAddress": "a@example.com"}]}
        )
        self.assertEqual(post.call_args.kwargs["headers"]["X-Postmark-Server-Token"], "test-only")
        deleted = {"Suppressions": [{"EmailAddress": "a@example.com", "Status": "Deleted"}]}
        with patch(POST, return_value=reply(200, deleted)) as post:
            self.assertTrue(
                push_broadcast_suppression(self.tenant, "a@example.com", suppress=False)
            )
        self.assertTrue(post.call_args.args[0].endswith("/newsletter/suppressions/delete"))

    def test_network_and_5xx_retry_but_failed_status_or_missing_route_does_not(self) -> None:
        for effect in (requests.ConnectionError(), reply(503, {}), reply(429, {})):
            with patch(POST, **outcome(effect)):
                with self.assertRaises(MailTransient):
                    push_broadcast_suppression(self.tenant, "a@example.com", suppress=True)
        failed = {"Suppressions": [{"EmailAddress": "a@example.com", "Status": "Failed"}]}
        with patch(POST, return_value=reply(200, failed)):
            self.assertFalse(
                push_broadcast_suppression(self.tenant, "a@example.com", suppress=True)
            )
        with patch(POST) as post:
            self.assertFalse(
                push_broadcast_suppression(self.other_tenant, "a@example.com", suppress=True)
            )
        post.assert_not_called()

    def test_schedule_runs_only_after_commit_and_falls_back_without_broker(self) -> None:
        with patch("notifications.tasks.sync_broadcast_suppression.delay") as delay:
            with self.captureOnCommitCallbacks(execute=False) as callbacks:
                schedule_broadcast_suppression(self.tenant, "a@example.com", suppress=True)
            delay.assert_not_called()
            for callback in callbacks:
                callback()
        delay.assert_called_once_with(self.tenant.pk, "a@example.com", True)
        ok = {"Suppressions": [{"Status": "Suppressed"}]}
        with (
            patch("notifications.tasks.sync_broadcast_suppression.delay", side_effect=OSError),
            patch(POST, return_value=reply(200, ok)) as post,
            self.captureOnCommitCallbacks(execute=True),
        ):
            schedule_broadcast_suppression(self.tenant, "a@example.com", suppress=True)
        post.assert_called_once()

    def test_task_resolves_tenant_and_unknown_tenant_is_a_noop(self) -> None:
        ok = {"Suppressions": [{"Status": "Suppressed"}]}
        with patch(POST, return_value=reply(200, ok)) as post:
            self.assertTrue(sync_broadcast_suppression(self.tenant.pk, "a@example.com", True))
            self.assertFalse(sync_broadcast_suppression(999999, "a@example.com", True))
        post.assert_called_once()

    def test_readonly_helpers_fail_closed(self) -> None:
        dump = {"Suppressions": [{"EmailAddress": " A@Example.com "}, {"EmailAddress": None}]}
        with patch(GET, return_value=reply(200, dump)) as get:
            self.assertEqual(fetch_broadcast_suppressions(self.tenant), {"a@example.com"})
        self.assertTrue(get.call_args.args[0].endswith("/newsletter/suppressions/dump"))
        stream = {"SubscriptionManagementConfiguration": {"UnsubscribeHandlingType": "Custom"}}
        with patch(GET, return_value=reply(200, stream)):
            self.assertEqual(stream_unsubscribe_handling(self.tenant), "Custom")
        for effect in (reply(401, {}), requests.Timeout()):
            with patch(GET, **outcome(effect)):
                with self.assertRaises(MailPermanent):
                    fetch_broadcast_suppressions(self.tenant)
                with self.assertRaises(MailPermanent):
                    stream_unsubscribe_handling(self.tenant)
