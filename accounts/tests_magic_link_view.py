"""Tests voor de magic-link aanvraag-view en de consume-view.

Kernzaken: geen account-enumeratie (zelfde respons bekend/onbekend), de toggle
sluit de route af (404), en een geldige link logt de klant daadwerkelijk in.
"""

from __future__ import annotations

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, override_settings

from accounts.models import CustomerAccount
from accounts.views.tokens import make_magic_login_token
from core.test_base import MadeFlowTestCase
from customers.models import Customer


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class MagicLinkRequestViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.email = "klant@example.com"
        self.shop_user = User.objects.create_user(
            username=self.email, email=self.email, password="geheim123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Klant Een",
            email=self.email,
            phone="0612345678",
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )
        # request.tenant valt in tests terug op de eerste tenant (= deze singleton);
        # zet magic-link expliciet aan (de migratie zet de seeded singleton uit).
        self.tenant.magic_link_enabled = True
        self.tenant.save(update_fields=["magic_link_enabled"])
        self.shop_client = Client()

    def test_get_toont_aanvraagformulier(self) -> None:
        resp = self.shop_client.get("/account/inloglink/")
        self.assertEqual(resp.status_code, 200)

    def test_bekend_en_onbekend_geven_zelfde_respons(self) -> None:
        bekend = self.shop_client.post("/account/inloglink/", {"email": self.email})
        onbekend = self.shop_client.post("/account/inloglink/", {"email": "niemand@example.com"})
        self.assertEqual(bekend.status_code, 200)
        self.assertEqual(onbekend.status_code, 200)
        # Identieke respons -> geen enumeratie via inhoud.
        self.assertEqual(bekend.content, onbekend.content)
        # Maar alleen het bekende adres kreeg echt een mail.
        self.assertEqual(len(mail.outbox), 1)

    def test_toggle_uit_geeft_404(self) -> None:
        self.tenant.magic_link_enabled = False
        self.tenant.save(update_fields=["magic_link_enabled"])
        resp = self.shop_client.get("/account/inloglink/")
        self.assertEqual(resp.status_code, 404)


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class LoginPageMagicLinkIntegrationTests(MadeFlowTestCase):
    """De inlogpagina toont de inloglink-optie alleen als de tenant 'm aan heeft."""

    def setUp(self) -> None:
        super().setUp()
        self.shop_client = Client()

    def test_toggle_aan_toont_inloglink_primair_en_wachtwoord_uitklap(self) -> None:
        self.tenant.magic_link_enabled = True
        self.tenant.save(update_fields=["magic_link_enabled"])
        resp = self.shop_client.get("/account/login/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertIn("Stuur me een inloglink", body)
        self.assertIn("Liever inloggen met wachtwoord?", body)
        self.assertIn("/account/inloglink/", body)  # magic-form action
        # Wachtwoord blijft bereikbaar (in de uitklap).
        self.assertIn('name="password"', body)

    def test_toggle_uit_toont_klassiek_wachtwoord_scherm(self) -> None:
        self.tenant.magic_link_enabled = False
        self.tenant.save(update_fields=["magic_link_enabled"])
        resp = self.shop_client.get("/account/login/")
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode()
        self.assertNotIn("Stuur me een inloglink", body)
        self.assertNotIn("Liever met wachtwoord?", body)
        self.assertIn('name="password"', body)


@override_settings(ROOT_URLCONF="shop.urls", ALLOWED_HOSTS=["*"])
class MagicLoginConsumeViewTests(MadeFlowTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.email = "klant@example.com"
        self.shop_user = User.objects.create_user(
            username=self.email, email=self.email, password="geheim123"
        )
        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Klant Een",
            email=self.email,
            phone="0612345678",
        )
        self.account = CustomerAccount.objects.create(
            user=self.shop_user,
            customer=self.customer,
            tenant=self.tenant,
            is_active=True,
        )
        self.shop_client = Client()

    def test_geldige_link_logt_in(self) -> None:
        token = make_magic_login_token(self.shop_user.pk)
        resp = self.shop_client.get(f"/account/inloglink/{token}/")
        self.assertEqual(resp.status_code, 302)
        self.assertIn("_auth_user_id", self.shop_client.session)
        self.assertEqual(self.shop_client.session["_auth_user_id"], str(self.shop_user.pk))

    def test_geldige_link_landt_op_mijn_bestellingen(self) -> None:
        """Zelfde landing als inloggen met wachtwoord, niet de webshop."""
        token = make_magic_login_token(self.shop_user.pk)
        resp = self.shop_client.get(f"/account/inloglink/{token}/")
        self.assertEqual(resp["Location"], "/account/bestellingen/")

    def test_ongeldig_token_redirect_naar_login_zonder_sessie(self) -> None:
        resp = self.shop_client.get("/account/inloglink/onzin-token/")
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("_auth_user_id", self.shop_client.session)

    def test_inactief_account_logt_niet_in(self) -> None:
        self.account.is_active = False
        self.account.save(update_fields=["is_active"])
        token = make_magic_login_token(self.shop_user.pk)
        resp = self.shop_client.get(f"/account/inloglink/{token}/")
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn("_auth_user_id", self.shop_client.session)
