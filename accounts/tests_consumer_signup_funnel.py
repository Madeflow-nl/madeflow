"""End-to-end: account aanmaken zonder bestelling.

De hele keten door de webshop heen: aanvraagpagina, mail, activatielink, naam en
wachtwoord, ingelogd op de bestellingen. Plus de twee harde regels van deze
route: de aanvraagpagina verraadt nooit of een adres bekend is, en een token van
de ene bakkerij werkt niet op de webshop van de andere.
"""

from __future__ import annotations

import re
from decimal import Decimal

from django.contrib.auth.models import User
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.services.consumer_signup import make_signup_token
from branding.models import BrandKit
from core.models import Tenant
from core.test_utils import delete_all_tenants
from customers.models import Customer
from orders.models import Order
from products.models import PriceCategory

WACHTWOORD = "TestWachtwoord123!"


@override_settings(ALLOWED_HOSTS=["*"])
class ConsumerSignupFunnelTests(TestCase):
    """Aanvraag, mail, activeren, ingelogd."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij Test", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")

    def _activate_path(self) -> str:
        """Het activatiepad uit de laatst verstuurde mail (staat in de HTML)."""
        self.assertEqual(len(mail.outbox), 1)
        alternatives = mail.outbox[0].alternatives  # type: ignore[union-attr]
        match = re.search(r"/account/activeren/[^/\"'\s]+/", str(alternatives[0][0]))
        self.assertIsNotNone(match, "geen activatielink in de mail")
        assert match is not None
        return match.group(0)

    def test_volledige_funnel(self) -> None:
        # 1. De aanvraagpagina staat er voor iedereen.
        resp = self.client.get("/account/aanmaken/", HTTP_HOST="bakkerij.nl")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Maak een account aan")
        self.assertContains(resp, "Stuur mij de link")

        # 2. Aanvragen levert de sent-staat en een mail, maar nog geen account.
        resp = self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Kijk in je mailbox")
        self.assertContains(resp, "nieuw@example.com")
        self.assertFalse(CustomerAccount.objects.exists())
        self.assertFalse(User.objects.filter(username="nieuw@example.com").exists())

        # 3. De link uit de mail toont het activeerformulier.
        activate_path = self._activate_path()
        resp = self.client.get(activate_path, HTTP_HOST="bakkerij.nl")
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Vul hier je gegevens in")
        self.assertContains(resp, "nieuw@example.com")
        self.assertContains(resp, 'name="first_name"')
        self.assertContains(resp, 'name="last_name"')
        self.assertContains(resp, "Account aanmaken")

        # 4. Naam en wachtwoord invullen maakt het account en logt in.
        resp = self.client.post(
            activate_path,
            {
                "first_name": "Jan",
                "last_name": "de Vries",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/account/bestellingen/", resp["Location"])
        self.assertIn("welkom=1", resp["Location"])
        self.assertIn("_auth_user_id", self.client.session)

        account = CustomerAccount.objects.get(tenant=self.tenant)
        self.assertEqual(account.user.username, "nieuw@example.com")
        self.assertEqual(account.user.first_name, "Jan")
        self.assertEqual(account.customer.name, "Jan de Vries")

        # 5. De welkomstmail staat klaar: precies twee mails in de hele funnel.
        account.refresh_from_db()
        self.assertIsNotNone(account.consumer_welcome_sent_at)

        # 6. De bestellingenpagina is bereikbaar als ingelogde klant.
        resp = self.client.get(resp["Location"], HTTP_HOST="bakkerij.nl")
        self.assertEqual(resp.status_code, 200)

    def test_met_welkomstscherm_geen_tweede_mail(self) -> None:
        """Het scherm vertelt hetzelfde; twee keer is een keer te veel."""
        self.tenant.welcome_screen_enabled = True
        self.tenant.save(update_fields=["welcome_screen_enabled"])

        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        resp = self.client.post(
            self._activate_path(),
            {
                "first_name": "Jan",
                "last_name": "",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )

        self.assertEqual(resp.status_code, 302)
        self.assertIn("/account/welkom/", resp["Location"])
        account = CustomerAccount.objects.get(tenant=self.tenant)
        self.assertIsNone(account.consumer_welcome_sent_at)

    def test_bestaande_klant_ziet_zijn_eerdere_bestelling(self) -> None:
        klant = Customer.objects.create(
            tenant=self.tenant, name="Naam Van De Bakker", email="bekend@example.com"
        )
        Order.objects.create(
            tenant=self.tenant,
            customer=klant,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            billing_name="Naam Van De Bakker",
            billing_email="bekend@example.com",
        )

        self.client.post(
            "/account/aanmaken/", {"email": "bekend@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        self.client.post(
            self._activate_path(),
            {
                "first_name": "Jan",
                "last_name": "",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )

        account = CustomerAccount.objects.get(tenant=self.tenant)
        self.assertEqual(account.customer_id, klant.pk)
        # De naam die de bakker zelf invoerde blijft staan.
        self.assertEqual(account.customer.name, "Naam Van De Bakker")
        self.assertEqual(Order.objects.filter(customer=account.customer).count(), 1)

    def test_telefoonnummer_komt_op_het_klantrecord(self) -> None:
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        self.client.post(
            self._activate_path(),
            {
                "first_name": "Jan",
                "last_name": "",
                "phone": "06 12345678",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )

        account = CustomerAccount.objects.get(tenant=self.tenant)
        self.assertEqual(account.customer.phone, "06 12345678")

    def test_telefoonnummer_mag_leeg_blijven(self) -> None:
        """Bij aanmelden zonder bestelling is een verplicht nummer een drempel."""
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        resp = self.client.post(
            self._activate_path(),
            {
                "first_name": "Jan",
                "last_name": "",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )

        self.assertEqual(resp.status_code, 302)
        self.assertEqual(CustomerAccount.objects.get(tenant=self.tenant).customer.phone, "")

    def test_maandbericht_uit_wordt_bewaard(self) -> None:
        """Zonder het vinkje mag de klant geen maandbericht krijgen."""
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        self.client.post(
            self._activate_path(),
            {
                "first_name": "Jan",
                "last_name": "",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )

        account = CustomerAccount.objects.get(tenant=self.tenant)
        self.assertFalse(account.customer.monthly_update_enabled)

    def test_maandbericht_aan_blijft_aan(self) -> None:
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        self.client.post(
            self._activate_path(),
            {
                "first_name": "Jan",
                "last_name": "",
                "monthly_update": "on",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )

        account = CustomerAccount.objects.get(tenant=self.tenant)
        self.assertTrue(account.customer.monthly_update_enabled)

    def test_toggle_hangt_aan_de_tenant_schakelaar(self) -> None:
        """De maandbericht-tekst is die van één bakkerij, dus niet voor iedereen."""
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        pad = self._activate_path()

        uit = self.client.get(pad, HTTP_HOST="bakkerij.nl")
        self.assertNotContains(uit, "1x per maand")

        self.tenant.welcome_screen_enabled = True
        self.tenant.save(update_fields=["welcome_screen_enabled"])
        aan = self.client.get(pad, HTTP_HOST="bakkerij.nl")
        self.assertContains(aan, "1x per maand")

    def test_maandbericht_zin_is_instelbaar(self) -> None:
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )
        pad = self._activate_path()
        self.tenant.welcome_screen_enabled = True
        self.tenant.save(update_fields=["welcome_screen_enabled"])
        brandkit = BrandKit.load(self.tenant)
        brandkit.maandbericht_tekst = "Stuur me nieuws over de bakkerij en de oogst."
        brandkit.save()
        # BrandKit.load cachet per tenant; laat de volgende test niet deze zin zien.
        self.addCleanup(cache.clear)

        response = self.client.get(pad, HTTP_HOST="bakkerij.nl")

        self.assertContains(response, "Stuur me nieuws over de bakkerij en de oogst.")
        self.assertNotContains(response, "het erf")

    def test_zwak_wachtwoord_houdt_de_ingevulde_naam_staan(self) -> None:
        """Alpine laat een zwak wachtwoord van 12 tekens door; de server weigert het.

        De klant mag dan niet zijn naam kwijtraken.
        """
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )

        resp = self.client.post(
            self._activate_path(),
            {
                "first_name": "Jan",
                "last_name": "de Vries",
                "new_password1": "123456789012",
                "new_password2": "123456789012",
            },
            HTTP_HOST="bakkerij.nl",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, 'value="Jan"')
        self.assertContains(resp, 'value="de Vries"')
        self.assertFalse(CustomerAccount.objects.exists())

    def test_lege_voornaam_geeft_de_foutregel_en_geen_account(self) -> None:
        self.client.post(
            "/account/aanmaken/", {"email": "nieuw@example.com"}, HTTP_HOST="bakkerij.nl"
        )

        resp = self.client.post(
            self._activate_path(),
            {
                "first_name": "",
                "last_name": "",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST="bakkerij.nl",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Vul je voornaam in.")
        self.assertFalse(CustomerAccount.objects.exists())


@override_settings(ALLOWED_HOSTS=["*"])
class SignupPaginaVerraadtNietsTests(TestCase):
    """De aanvraagpagina ziet er hetzelfde uit voor een bekend en een onbekend adres."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij Test", slug="bakkerij", domain="bakkerij.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant, name="Retail", slug="retail")
        klant = Customer.objects.create(
            tenant=self.tenant, name="Bekende Klant", email="bekend@example.com"
        )
        user = User.objects.create_user(username="bekend@example.com", email="bekend@example.com")
        CustomerAccount.objects.create(user=user, customer=klant, tenant=self.tenant)

    def _body(self, email: str) -> str:
        mail.outbox.clear()
        resp = self.client.post("/account/aanmaken/", {"email": email}, HTTP_HOST="bakkerij.nl")
        self.assertEqual(resp.status_code, 200)
        return resp.content.decode().replace(email, "ADRES")

    def test_bekend_en_onbekend_geven_dezelfde_pagina(self) -> None:
        onbekend = self._body("onbekend@example.com")
        bekend = self._body("bekend@example.com")

        self.assertEqual(onbekend, bekend)

    def test_bekend_adres_krijgt_een_herstel_link_geen_tweede_account(self) -> None:
        self._body("bekend@example.com")

        self.assertEqual(len(mail.outbox), 1)
        alternatives = mail.outbox[0].alternatives  # type: ignore[union-attr]
        html = str(alternatives[0][0])
        self.assertIn("/account/wachtwoord-instellen/", html)
        self.assertNotIn("/account/activeren/", html)
        self.assertEqual(CustomerAccount.objects.count(), 1)


@override_settings(ALLOWED_HOSTS=["*"])
class SignupCrossTenantFunnelTests(TestCase):
    """Een activatietoken van bakkerij A geeft op de webshop van B de foutpagina."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant_a = Tenant.objects.create(
            domain_verified=True, id=1, name="Bakkerij A", slug="bakker-a", domain="bakker-a.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant_a, name="Retail", slug="retail")
        self.tenant_b = Tenant.objects.create(
            domain_verified=True, id=2, name="Bakkerij B", slug="bakker-b", domain="bakker-b.nl"
        )
        PriceCategory.objects.create(tenant=self.tenant_b, name="Retail", slug="retail")

    def test_token_van_a_werkt_niet_op_b(self) -> None:
        token = make_signup_token(self.tenant_a, "jan@example.com")

        resp = self.client.get(f"/account/activeren/{token}/", HTTP_HOST="bakker-b.nl")

        self.assertEqual(resp.status_code, 400)
        self.assertContains(resp, "Ongeldige of verlopen link", status_code=400)
        self.assertFalse(CustomerAccount.objects.exists())
