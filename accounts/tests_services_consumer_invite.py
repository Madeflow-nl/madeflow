"""Account-uitnodiging vanaf de bevestigingspagina (R1-regressie).

`docs/audit/REDTEAM_2026-08-19.md` R1: wie alleen het e-mailadres van een klant
kende kon via een gast-bestelling + "account aanmaken" inloggen op het
klantrecord van die klant. De aanvraag mag daarom niets meer muteren en niemand
inloggen; alleen de link uit de mail maakt het account.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core import mail
from django.test import Client, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.services.consumer_invite import (
    consumer_welcome_redirect_url,
    load_consumer_invite_order,
    make_consumer_invite_token,
    send_consumer_account_invite,
)
from core.test_base import MadeFlowTestCase, TwoTenantTestCase
from orders.models import Order

INVITE_PATH_RE = re.compile(r"/account/aanmaken/[^/\"'\s]+/")


@override_settings(ROOT_URLCONF="shop.urls")
class ConsumerInviteBase(MadeFlowTestCase):
    """Gast-order op het e-mailadres van een bestaande klant met historie."""

    def setUp(self) -> None:
        super().setUp()
        self.customer.email = "slachtoffer@example.com"
        self.customer.save(update_fields=["email"])
        # Historie van het slachtoffer: mag nooit zichtbaar worden voor de aanvaller.
        self.history = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now() - timedelta(days=30),
            total=Decimal("99.00"),
        )
        # De order die de aanvaller zelf als gast plaatst, op hetzelfde klantrecord.
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
            billing_email="slachtoffer@example.com",
        )
        self.plain_token = self.order.set_tracking_token()
        self.order.save()
        self.anon = Client()
        self.url = f"/bevestiging/{self.plain_token}/account/"

    def mail_html(self) -> str:
        """De HTML-variant van de laatst verstuurde mail (links staan alleen daar)."""
        self.assertEqual(len(mail.outbox), 1)
        alternatives = mail.outbox[0].alternatives  # type: ignore[union-attr]
        return str(alternatives[0][0])

    def invite_path(self) -> str:
        """Het uitnodigingspad uit de laatst verstuurde mail."""
        match = INVITE_PATH_RE.search(self.mail_html())
        self.assertIsNotNone(match, "geen uitnodigingslink in de mail")
        assert match is not None
        return match.group(0)


class ConsumerInviteRequestTests(ConsumerInviteBase):
    """De POST op de bevestigingspagina: geen mutatie, geen sessie, neutraal."""

    def test_aanvraag_maakt_geen_account_en_logt_niet_in(self) -> None:
        """R1-regressie: alleen het e-mailadres kennen geeft geen toegang."""
        resp = self.anon.post(self.url)

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        self.assertFalse(
            CustomerAccount.objects.filter(customer=self.customer, tenant=self.tenant).exists()
        )
        self.assertNotIn("_auth_user_id", self.anon.session)

        # En de historie van het slachtoffer blijft dus onbereikbaar.
        orders_resp = self.anon.get("/account/bestellingen/")
        self.assertEqual(orders_resp.status_code, 302)
        self.assertTrue(orders_resp["Location"].startswith("/account/login/"))

    def test_aanvraag_mailt_uitnodiging_naar_klantadres(self) -> None:
        self.anon.post(self.url)

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["slachtoffer@example.com"])
        self.assertIn("/account/aanmaken/", self.mail_html())

    def test_meegestuurd_wachtwoord_wordt_genegeerd(self) -> None:
        """De aanvrager kan geen wachtwoord zetten, ook niet via de body."""
        resp = self.anon.post(
            self.url,
            data='{"password": "AanvallerWachtwoord123!"}',
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.filter(username="slachtoffer@example.com").exists())

    def test_bestaand_account_geeft_zelfde_respons(self) -> None:
        """Geen enumeratie-orakel: identieke respons met en zonder account."""
        zonder_account = self.anon.post(self.url).json()
        mail.outbox.clear()

        user = User.objects.create_user(
            username="slachtoffer@example.com",
            email="slachtoffer@example.com",
            password="OorspronkelijkWachtwoord123!",
        )
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)

        met_account = self.anon.post(self.url)
        self.assertEqual(met_account.status_code, 200)
        self.assertEqual(met_account.json(), zonder_account)
        self.assertNotIn("_auth_user_id", self.anon.session)
        # Er gaat een herstel-link naar de eigenaar, geen uitnodiging.
        self.assertEqual(mail.outbox[0].to, ["slachtoffer@example.com"])
        self.assertIn("/account/wachtwoord-instellen/", self.mail_html())
        self.assertNotIn("/account/aanmaken/", self.mail_html())

    def test_onbekend_tracking_token_geeft_404(self) -> None:
        resp = self.anon.post("/bevestiging/00000000-0000-0000-0000-000000000000/account/")
        self.assertEqual(resp.status_code, 404)

    def test_get_niet_toegestaan(self) -> None:
        self.assertEqual(self.anon.get(self.url).status_code, 405)


class ConsumerInviteSetupTests(ConsumerInviteBase):
    """De link uit de mail: pas hier ontstaat het account."""

    def test_link_uit_mail_zet_wachtwoord_en_logt_in(self) -> None:
        self.anon.post(self.url)
        path = self.invite_path()

        page = self.anon.get(path)
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, "Account aanmaken")

        resp = self.anon.post(
            path,
            {
                "new_password1": "EchteKlantWachtwoord123!",
                "new_password2": "EchteKlantWachtwoord123!",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/account/bestellingen/", resp["Location"])
        self.assertIn("welkom=1", resp["Location"])
        self.assertIn("_auth_user_id", self.anon.session)

        account = CustomerAccount.objects.get(customer=self.customer, tenant=self.tenant)
        self.assertEqual(account.user.username, "slachtoffer@example.com")
        self.assertTrue(account.user.check_password("EchteKlantWachtwoord123!"))

    def test_ingelogde_klant_ziet_eigen_bestellingen(self) -> None:
        self.anon.post(self.url)
        self.anon.post(
            self.invite_path(),
            {
                "new_password1": "EchteKlantWachtwoord123!",
                "new_password2": "EchteKlantWachtwoord123!",
            },
        )

        orders_resp = self.anon.get("/account/bestellingen/")
        self.assertEqual(orders_resp.status_code, 200)

    def test_niet_matchende_wachtwoorden_maken_geen_account(self) -> None:
        self.anon.post(self.url)
        resp = self.anon.post(
            self.invite_path(),
            {"new_password1": "EchteKlantWachtwoord123!", "new_password2": "Anders123!"},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "komen niet overeen")
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())
        self.assertNotIn("_auth_user_id", self.anon.session)

    def test_zwak_wachtwoord_wordt_geweigerd(self) -> None:
        self.anon.post(self.url)
        resp = self.anon.post(
            self.invite_path(),
            {"new_password1": "1234", "new_password2": "1234"},
        )

        self.assertEqual(resp.status_code, 200)
        self.assertFalse(CustomerAccount.objects.filter(customer=self.customer).exists())

    def test_link_werkt_maar_een_keer(self) -> None:
        self.anon.post(self.url)
        path = self.invite_path()
        self.anon.post(
            path,
            {
                "new_password1": "EchteKlantWachtwoord123!",
                "new_password2": "EchteKlantWachtwoord123!",
            },
        )

        tweede = Client().get(path)
        self.assertEqual(tweede.status_code, 400)
        self.assertContains(tweede, "bestaat al een account", status_code=400)

    def test_geknoeid_token_geeft_400(self) -> None:
        resp = self.anon.get("/account/aanmaken/nepnepnep/")
        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "Ongeldige of verlopen link", status_code=400)

    def test_verlopen_token_geeft_400(self) -> None:
        token = make_consumer_invite_token(self.order)
        with patch("accounts.services.consumer_invite.INVITE_MAX_AGE", -1):
            resp = self.anon.get(f"/account/aanmaken/{token}/")
        self.assertEqual(resp.status_code, 400)


class ConsumerInviteServiceTests(ConsumerInviteBase):
    """Service-laag: token-contract en verzendbeslissing."""

    def test_load_consumer_invite_order_rondrit(self) -> None:
        token = make_consumer_invite_token(self.order)
        self.assertEqual(load_consumer_invite_order(token, self.tenant), self.order)

    def test_load_consumer_invite_order_weigert_rommel(self) -> None:
        self.assertIsNone(load_consumer_invite_order("geen-token", self.tenant))

    def test_send_consumer_account_invite_zonder_email(self) -> None:
        """Fail-closed: klant zonder e-mailadres levert geen mail en geen fout."""
        self.customer.email = ""
        self.customer.save(update_fields=["email"])

        self.assertFalse(send_consumer_account_invite(self.order, self.tenant))
        self.assertEqual(len(mail.outbox), 0)

    def test_consumer_welcome_redirect_url_heeft_welkom_parameters(self) -> None:
        url = consumer_welcome_redirect_url(self.order)
        self.assertIn("/account/bestellingen/", url)
        self.assertIn("welkom=1", url)
        self.assertIn("dagnaam=", url)


@override_settings(ROOT_URLCONF="shop.urls")
class ConsumerInviteTenantIsolationTests(TwoTenantTestCase):
    """Een uitnodigingstoken van tenant A werkt nooit bij tenant B."""

    def test_token_van_andere_tenant_wordt_geweigerd(self) -> None:
        order = Order.objects.create(
            tenant=self.other_tenant,
            customer=self.other_customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        token = make_consumer_invite_token(order)

        self.assertEqual(load_consumer_invite_order(token, self.other_tenant), order)
        self.assertIsNone(load_consumer_invite_order(token, self.tenant))
