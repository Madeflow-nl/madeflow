"""
End-to-end test: consumer account funnel.

Tests the complete flow:
  Confirmation page → account creation → login → welcome email → opt-in
"""

from __future__ import annotations

import re
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.services import send_consumer_welcome_email
from core.models import Tenant
from core.test_utils import delete_all_tenants
from customers.models import Customer
from notifications.context import build_order_confirmation_context
from orders.models import Order
from products.models import PriceCategory


@override_settings(ALLOWED_HOSTS=["*"])
class TestConsumerAccountFunnel(TestCase):
    """Full funnel: confirmation page → account → welcome email → opt-in."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij Test", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan de Bakker", email="jan@example.com"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            billing_name="Jan de Bakker",
            billing_email="jan@example.com",
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()

    def _invite_path(self) -> str:
        """Het uitnodigingspad uit de laatst verstuurde mail (staat in de HTML)."""
        self.assertEqual(len(mail.outbox), 1)
        alternatives = mail.outbox[0].alternatives  # type: ignore[union-attr]
        html = str(alternatives[0][0])
        match = re.search(r"/account/aanmaken/[^/\"'\s]+/", html)
        self.assertIsNotNone(match, "geen uitnodigingslink in de mail")
        assert match is not None
        mail.outbox.clear()
        return match.group(0)

    def test_full_funnel_happy_path(self) -> None:
        # 1. GET confirmation page — account block visible
        resp = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.context["has_account"])
        self.assertContains(resp, "account-blok")

        # 2. POST vraagt een uitnodiging aan (maakt zelf geen account, R1)
        resp = self.client.post(
            f"/bevestiging/{self.plain_token}/account/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertTrue(data["ok"])
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())

        # 2b. Pas de link uit de mail zet het wachtwoord en maakt het account
        invite_path = self._invite_path()
        resp = self.client.post(
            invite_path,
            {
                "new_password1": "TestWachtwoord123!",
                "new_password2": "TestWachtwoord123!",
            },
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 302)

        # 3. User + CustomerAccount exist
        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        self.assertEqual(account.user.username, "jan@example.com")

        # 4. User is logged in
        self.assertIn("_auth_user_id", self.client.session)

        # 5. Welcome email was sent (consumer_welcome_sent_at set)
        account.refresh_from_db()
        self.assertIsNotNone(account.consumer_welcome_sent_at)

        # 6. De welkom-mail loopt via de queue (async); render 'm direct en check
        #    de inhoud (opt-in + reminder-link). Geen mail.outbox in de test - de
        #    echte verzending gebeurt in de worker (zoals de andere queue-mails).
        from notifications.email_queue._renderers import render_consumer_welcome

        subject, html_body, _plain, _from = render_consumer_welcome(
            self.tenant.id, {"account_id": account.id}
        )
        self.assertIn("Welkom", subject)
        self.assertIn("herinnering/activeer/", html_body)
        self.assertIn("wachtwoord-vergeten", html_body)

        # 7. GET opt-in endpoint with token + dag
        token = str(account.reminder_unsubscribe_token)
        resp = self.client.get(
            f"/account/herinnering/activeer/{token}/?dag=3",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Herinnering ingesteld")
        account.refresh_from_db()
        self.assertEqual(account.reminder_days, [3])

        # 8. Second click — idempotent "already set"
        resp = self.client.get(
            f"/account/herinnering/activeer/{token}/?dag=5",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "staat al aan")
        account.refresh_from_db()
        self.assertEqual(account.reminder_days, [3])  # unchanged

    def test_funnel_existing_account(self) -> None:
        # Pre-create account
        user = User.objects.create_user(
            username="jan@example.com", email="jan@example.com", password="pw"
        )
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)

        # GET confirmation page — "already has account"
        resp = self.client.get(
            f"/bevestiging/{self.plain_token}/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["has_account"])

        # Confirmation email context also reflects has_account
        ctx = build_order_confirmation_context(self.order)
        self.assertTrue(ctx["has_account"])

    def test_funnel_email_cta(self) -> None:
        # Without account: CTA present
        ctx = build_order_confirmation_context(self.order)
        self.assertFalse(ctx["has_account"])
        self.assertIn(str(self.order.tracking_token), ctx["create_account_url"])

        # With account: CTA absent
        user = User.objects.create_user(
            username="jan@example.com", email="jan@example.com", password="pw"
        )
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        ctx = build_order_confirmation_context(self.order)
        self.assertTrue(ctx["has_account"])
        self.assertEqual(ctx["create_account_url"], "")

    def test_funnel_duplicate_email(self) -> None:
        """Bestaand e-mailadres: neutrale 200 en geen nieuw account (R1)."""
        User.objects.create_user(username="jan@example.com", password="old")

        resp = self.client.post(
            f"/bevestiging/{self.plain_token}/account/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_funnel_idempotent_welcome_email(self) -> None:
        # Create account and send welcome email
        resp = self.client.post(
            f"/bevestiging/{self.plain_token}/account/",
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 200)
        resp = self.client.post(
            self._invite_path(),
            {
                "new_password1": "TestWachtwoord123!",
                "new_password2": "TestWachtwoord123!",
            },
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 302)
        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        self.assertIsNotNone(account.consumer_welcome_sent_at)

        # Reset outbox
        mail.outbox.clear()

        # Second call should not send
        with patch("accounts.services.send_email", return_value=True) as mock_send:
            result = send_consumer_welcome_email(account, self.order)
        self.assertFalse(result)
        mock_send.assert_not_called()
