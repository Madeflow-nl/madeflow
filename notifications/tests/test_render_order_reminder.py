"""Renderer-tests voor ``render_order_reminder`` (COMMIT_3).

De reminder-renderer hangt aan ``account_id`` en bouwt het auto-login-token vers
per render (anders dan ``consumer_welcome``, dat een opgeslagen token gebruikt).
Dekt: registratie in de registry, vers token per render, en fail-closed bij een
tenant-mismatch / ontbrekend ``account_id``.
"""

from __future__ import annotations

from unittest.mock import patch

from django.contrib.auth.models import User

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from notifications.email_queue._renderers import render_order_reminder
from notifications.email_queue.tasks import MAIL_TYPE_REGISTRY
from notifications.exceptions import MailgunPermanent


class RenderOrderReminderTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "reminder@example.com"
        self.customer.save(update_fields=["email"])
        self.account_user = User.objects.create_user(
            username="reminder@example.com",
            email="reminder@example.com",
            password="x",
        )
        self.account = CustomerAccount.objects.create(
            user=self.account_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
            reminder_days=[3],
        )

    def test_registered_in_registry(self) -> None:
        self.assertIn("order_reminder", MAIL_TYPE_REGISTRY)
        self.assertIs(MAIL_TYPE_REGISTRY["order_reminder"], render_order_reminder)

    def test_renders_subject_and_body(self) -> None:
        subject, html, plain, from_email = render_order_reminder(
            self.tenant.pk, {"account_id": self.account.pk}
        )
        self.assertIn("bestellen", subject.lower())
        self.assertTrue(html.strip())
        self.assertTrue(plain.strip())
        self.assertIn("@", from_email)

    def test_fresh_token_per_render(self) -> None:
        """Elke render genereert een vers auto-login-token (geen opgeslagen waarde)."""
        from itertools import count

        counter = count(1)

        def _fresh(_user_id: int) -> str:
            return f"TOKEN_{next(counter)}"

        with patch("accounts.views.make_shop_auto_login_token", side_effect=_fresh) as mock_token:
            _, html_one, _, _ = render_order_reminder(
                self.tenant.pk, {"account_id": self.account.pk}
            )
            first_calls = mock_token.call_count
            _, html_two, _, _ = render_order_reminder(
                self.tenant.pk, {"account_id": self.account.pk}
            )

        # Token wordt vers gegenereerd binnen elke render (>= 1 call per render).
        self.assertGreaterEqual(first_calls, 1)
        self.assertGreater(mock_token.call_count, first_calls)
        self.assertIn("TOKEN_1", html_one)
        self.assertNotIn("TOKEN_1", html_two)
        self.assertNotEqual(html_one, html_two)

    def test_tenant_mismatch_fails_closed(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_reminder(self.tenant.pk + 999, {"account_id": self.account.pk})

    def test_missing_account_id_fails_closed(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_reminder(self.tenant.pk, {})

    def test_unknown_account_fails_closed(self) -> None:
        with self.assertRaises(MailgunPermanent):
            render_order_reminder(self.tenant.pk, {"account_id": 9_999_999})
