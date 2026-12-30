"""Tests voor de guest account-prompt partial (COMMIT_19).

Tests dekken: banner zichtbaar voor guest op confirmation + order_status,
verborgen voor ingelogde user, en inline login-hint bij bestaand mailadres.
"""

from __future__ import annotations

import json
from datetime import time, timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from core.test_base import MadeFlowTestCase
from orders.models import Order, PickupLocation


@override_settings(ROOT_URLCONF="shop.urls")
class AccountPromptTestBase(MadeFlowTestCase):
    """Order met tracking_token + guest-state."""

    def setUp(self) -> None:
        super().setUp()
        self.tenant.cutoff_time = time(18, 0)
        self.tenant.order_cutoff_days = 1
        self.tenant.save()
        self.location = PickupLocation.objects.create(
            tenant=self.tenant, name="Shop", address="X 1"
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="pending",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            pickup_date=timezone.localdate() + timedelta(days=5),
            pickup_location=self.location,
            billing_email="klant@example.com",
        )
        # MadeFlowTestCase logged self.user in als staff. Guest-tests gebruiken anon client.
        from django.test import Client

        self.anon = Client()


class ConfirmationPromptTests(AccountPromptTestBase):
    """Confirmation-pagina account-prompt."""

    def test_guest_sees_account_prompt(self) -> None:
        response = self.anon.get(f"/bevestiging/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Bewaar je bestelling", content)
        self.assertIn("Maak een gratis account", content)

    def test_guest_sees_cutoff_text_in_prompt(self) -> None:
        """Cutoff dag-ervoor 18:00 -> tekst bevat 'voor 18:00 uur'."""
        response = self.anon.get(f"/bevestiging/{self.order.tracking_token}/")
        content = response.content.decode()
        self.assertIn("18:00", content)
        self.assertIn("wijzigen", content)

    def test_logged_in_user_no_prompt_on_confirmation(self) -> None:
        """Ingelogde user (self.user): geen account-prompt op bevestiging.

        Spiegelt de gate die order_status.html al had; voorkomt dat een
        ingelogde klant het verwarrende 'maak account aan'-vak ziet.
        """
        response = self.client.get(f"/bevestiging/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn("Bewaar je bestelling", content)

    def test_account_existing_email_geeft_neutrale_respons(self) -> None:
        """create_consumer_account_view: bestaand account -> zelfde 200 als zonder.

        Was een 409 met login_url voor een inline hint; dat verklapte welke
        e-mailadressen een account hebben. Sinds R1 is de respons neutraal en
        gaat de hint (mail of herstel-link) naar de mailbox van de klant zelf.
        """
        zonder_account = self.anon.post(f"/bevestiging/{self.order.tracking_token}/account/").json()

        other_user = User.objects.create_user(username="klant", password="pw")
        CustomerAccount.objects.create(user=other_user, customer=self.customer, tenant=self.tenant)
        response = self.anon.post(
            f"/bevestiging/{self.order.tracking_token}/account/",
            data=json.dumps({"password": "GoedWachtwoord123!"}),
            content_type="application/json",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), zonder_account)
        self.assertNotIn("_auth_user_id", self.anon.session)


class OrderStatusPromptTests(AccountPromptTestBase):
    """Order-status-pagina account-prompt (COMMIT_19 uitbreiding)."""

    def test_guest_sees_account_prompt_on_order_status(self) -> None:
        response = self.anon.get(f"/bestelling/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Bewaar je bestelling", content)

    def test_logged_in_user_no_prompt_on_order_status(self) -> None:
        """Ingelogde user (self.user staff): geen account-prompt."""
        response = self.client.get(f"/bestelling/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn("Bewaar je bestelling", content)


class OrderStatusOwnerLinkTests(AccountPromptTestBase):
    """Owner-knop 'Bekijken / wijzigen' op order-status pagina."""

    def test_owner_sees_edit_button(self) -> None:
        """Ingelogde user met allows_on_account-account voor deze customer: knop zichtbaar."""
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=True,
            is_active=True,
        )
        self.client.force_login(self.user)
        response = self.client.get(f"/bestelling/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Bekijken / wijzigen", content)
        self.assertIn(f"/account/bestellingen/{self.order.id}/wijzig/", content)

    def test_guest_no_edit_button(self) -> None:
        """Anonieme bezoeker met tracking_token: geen owner-knop."""
        response = self.anon.get(f"/bestelling/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn("Bekijken / wijzigen", content)

    def test_logged_in_non_owner_no_edit_button(self) -> None:
        """Ingelogde user zonder CustomerAccount voor deze customer: geen knop."""
        response = self.client.get(f"/bestelling/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertNotIn("Bekijken / wijzigen", content)

    def test_owner_without_allows_on_account_sees_edit_button(self) -> None:
        """Ingelogde klant met account ziet de knop ook zonder allows_on_account.

        `allows_on_account` is een B2B-betaalmethode-flag en mag de
        Bekijken/wijzigen-knop NIET blokkeren. Sluit aan op shop_order_edit
        view die zelf ook zonder allows_on_account-check werkt.
        """
        CustomerAccount.objects.create(
            user=self.user,
            customer=self.customer,
            tenant=self.tenant,
            allows_on_account=False,
            is_active=True,
        )
        self.client.force_login(self.user)
        response = self.client.get(f"/bestelling/{self.order.tracking_token}/")
        self.assertEqual(response.status_code, 200)
        content = response.content.decode()
        self.assertIn("Bekijken / wijzigen", content)
