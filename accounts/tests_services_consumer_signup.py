"""Account aanmaken zonder bestelling: token, verstuur-kant en activeer-kant.

De R1-regel uit `docs/audit/REDTEAM_2026-08-19.md` blijft ook op deze route
staan: alleen wie de mailbox opent krijgt een account. De aanvraag mailt
hoogstens, muteert niets en verraadt niet of een adres bekend is.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core import mail
from django.test import override_settings
from django.utils import timezone

from accounts.models import CustomerAccount
from accounts.services.consumer_signup import (
    activate_signup,
    load_signup_context,
    load_signup_email,
    make_signup_token,
    send_signup_link,
    signup_welcome_redirect_url,
)
from core.models import Tenant
from core.test_base import FrozenTimeMixin, MadeFlowTestCase, TwoTenantTestCase
from customers.models import Customer
from orders.models import Order
from products.models import PriceCategory

ACTIVATE_PATH_RE = re.compile(r"/account/activeren/[^/\"'\s]+/")


def mail_html(index: int = 0) -> str:
    """HTML-variant van een verstuurde mail (de link staat in de href, niet in de tekst)."""
    alternatives = mail.outbox[index].alternatives  # type: ignore[union-attr]
    return str(alternatives[0][0])


class SignupTokenTests(MadeFlowTestCase):
    """make_signup_token / load_signup_email: rondrit en fail-closed vangnetten."""

    def test_roundtrip_geeft_adres_in_kleine_letters(self) -> None:
        token = make_signup_token(self.tenant, "  Jan@Mail.nl  ")
        self.assertEqual(load_signup_email(token, self.tenant), "jan@mail.nl")

    def test_context_zonder_vrijgegeven_taal_heeft_lege_taal(self) -> None:
        # NL-only bakkerij: de gasttaal reist niet mee (taalgeval in tests_signup_language).
        context = load_signup_context(
            make_signup_token(self.tenant, "Jan@Mail.nl", "fr"), self.tenant
        )
        assert context is not None
        self.assertEqual((context.email, context.language), ("jan@mail.nl", ""))
        self.assertIsNone(load_signup_context("onzin", self.tenant))

    def test_geknoeid_token_geeft_none(self) -> None:
        token = make_signup_token(self.tenant, "jan@mail.nl")
        self.assertIsNone(load_signup_email(token + "x", self.tenant))

    def test_verlopen_token_geeft_none(self) -> None:
        token = make_signup_token(self.tenant, "jan@mail.nl")
        with patch("accounts.services.consumer_signup.SIGNUP_MAX_AGE", -1):
            self.assertIsNone(load_signup_email(token, self.tenant))

    def test_order_invite_token_komt_er_niet_door(self) -> None:
        """Een token van de order-uitnodiging (andere salt en scope) faalt closed."""
        from accounts.services.consumer_invite import make_consumer_invite_token

        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        self.assertIsNone(load_signup_email(make_consumer_invite_token(order), self.tenant))


class SignupTokenCrossTenantTests(TwoTenantTestCase):
    """Een token van bakkerij A werkt nooit op de webshop van bakkerij B."""

    def test_token_van_andere_tenant_geeft_none(self) -> None:
        token = make_signup_token(self.tenant, "jan@mail.nl")
        self.assertIsNone(load_signup_email(token, self.other_tenant))

    def test_activeren_met_token_van_andere_tenant_maakt_niets_aan(self) -> None:
        token = make_signup_token(self.tenant, "jan@mail.nl")
        self.assertIsNone(load_signup_email(token, self.other_tenant))
        self.assertFalse(User.objects.filter(username="jan@mail.nl").exists())
        self.assertFalse(Customer.objects.filter(email="jan@mail.nl").exists())


class SendSignupLinkTests(MadeFlowTestCase):
    """send_signup_link: drie gevallen, altijd dezelfde (lege) uitkomst naar buiten."""

    def test_onbekend_adres_krijgt_activatielink(self) -> None:
        send_signup_link(self.tenant, "nieuw@example.com")

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["nieuw@example.com"])
        self.assertRegex(mail_html(), ACTIVATE_PATH_RE)

    def test_activatielink_uit_de_mail_draagt_het_adres(self) -> None:
        send_signup_link(self.tenant, "Nieuw@Example.com")

        match = ACTIVATE_PATH_RE.search(mail_html())
        assert match is not None
        token = match.group(0).split("/")[3]
        self.assertEqual(load_signup_email(token, self.tenant), "nieuw@example.com")

    def test_bestaand_account_krijgt_herstel_link_geen_activatielink(self) -> None:
        self.customer.email = "bekend@example.com"
        self.customer.save(update_fields=["email"])
        user = User.objects.create_user(username="bekend@example.com", email="bekend@example.com")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)

        send_signup_link(self.tenant, "bekend@example.com")

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["bekend@example.com"])
        self.assertNotRegex(mail_html(), ACTIVATE_PATH_RE)
        self.assertIn("/account/wachtwoord-instellen/", mail_html())

    def test_user_bij_andere_tenant_krijgt_ook_een_mail(self) -> None:
        """Geen stille tak: anders verraadt de responstijd dat het adres bestaat.

        De link loopt bij het activeren fail-closed vast; de klant ziet daar de
        uitleg plus een weg naar inloggen, in plaats van eeuwig te wachten op een
        mail die nooit komt.
        """
        User.objects.create_user(username="elders@example.com", email="elders@example.com")

        send_signup_link(self.tenant, "elders@example.com")

        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["elders@example.com"])
        self.assertRegex(mail_html(), ACTIVATE_PATH_RE)

    def test_elke_tak_verstuurt_precies_een_mail(self) -> None:
        """Geen timing-orakel: de duur van het verzoek mag niets zeggen."""
        self.customer.email = "bekend@example.com"
        self.customer.save(update_fields=["email"])
        bekend = User.objects.create_user(username="bekend@example.com", email="bekend@example.com")
        CustomerAccount.objects.create(user=bekend, customer=self.customer, tenant=self.tenant)
        User.objects.create_user(username="elders@example.com", email="elders@example.com")

        for address in ("onbekend@example.com", "bekend@example.com", "elders@example.com"):
            with self.subTest(address=address):
                mail.outbox.clear()
                send_signup_link(self.tenant, address)
                self.assertEqual(len(mail.outbox), 1)
                self.assertEqual(mail.outbox[0].to, [address])

    def test_leeg_adres_doet_niets(self) -> None:
        send_signup_link(self.tenant, "   ")
        self.assertEqual(len(mail.outbox), 0)

    def test_alle_drie_de_gevallen_verlopen_zonder_fout(self) -> None:
        """De view kan altijd dezelfde respons tonen: geen enkel geval raist."""
        self.customer.email = "bekend@example.com"
        self.customer.save(update_fields=["email"])
        bekend = User.objects.create_user(username="bekend@example.com", email="bekend@example.com")
        CustomerAccount.objects.create(user=bekend, customer=self.customer, tenant=self.tenant)
        User.objects.create_user(username="elders@example.com", email="elders@example.com")

        for address in ("onbekend@example.com", "bekend@example.com", "elders@example.com"):
            with self.subTest(address=address):
                send_signup_link(self.tenant, address)

    def test_aanvraag_maakt_geen_account_aan(self) -> None:
        send_signup_link(self.tenant, "nieuw@example.com")

        self.assertFalse(User.objects.filter(username="nieuw@example.com").exists())
        self.assertFalse(CustomerAccount.objects.filter(tenant=self.tenant).exists())


class ActivateSignupTests(MadeFlowTestCase):
    """activate_signup: account, naam, koppeling aan bestaand klantrecord, fail-closed."""

    def test_maakt_klant_user_en_account(self) -> None:
        account = activate_signup(
            tenant=self.tenant,
            email="jan@mail.nl",
            first_name="Jan",
            last_name="de Vries",
            password="Zeer-Geheim-2026",
        )

        self.assertEqual(account.customer.name, "Jan de Vries")
        self.assertEqual(account.customer.email, "jan@mail.nl")
        self.assertEqual(account.user.username, "jan@mail.nl")
        self.assertEqual(account.user.first_name, "Jan")
        self.assertEqual(account.user.last_name, "de Vries")
        self.assertTrue(account.user.check_password("Zeer-Geheim-2026"))

    def test_zonder_achternaam_is_de_klantnaam_de_voornaam(self) -> None:
        account = activate_signup(
            tenant=self.tenant,
            email="jan@mail.nl",
            first_name="Jan",
            last_name="",
            password="Zeer-Geheim-2026",
        )

        self.assertEqual(account.customer.name, "Jan")
        self.assertEqual(account.user.last_name, "")

    def test_hoofdletter_adres_geeft_een_klant_in_kleine_letters(self) -> None:
        token = make_signup_token(self.tenant, "Jan@Mail.nl")
        email = load_signup_email(token, self.tenant)
        assert email is not None

        account = activate_signup(
            tenant=self.tenant,
            email=email,
            first_name="Jan",
            last_name="",
            password="Zeer-Geheim-2026",
        )

        self.assertEqual(account.user.username, "jan@mail.nl")
        self.assertEqual(Customer.objects.filter(email__iexact="jan@mail.nl").count(), 1)

    def test_koppelt_aan_bestaand_klantrecord_met_historie(self) -> None:
        self.customer.email = "bekend@example.com"
        self.customer.name = "Naam Van De Bakker"
        self.customer.save(update_fields=["email", "name"])
        order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now() - timedelta(days=30),
            total=Decimal("99.00"),
        )

        account = activate_signup(
            tenant=self.tenant,
            email="bekend@example.com",
            first_name="Jan",
            last_name="de Vries",
            password="Zeer-Geheim-2026",
        )

        self.assertEqual(account.customer.pk, self.customer.pk)
        self.assertEqual(account.customer.name, "Naam Van De Bakker")
        self.assertIn(order, Order.objects.filter(customer=account.customer))

    def test_bestaand_klantrecord_met_hoofdletters_geeft_een_bruikbare_login(self) -> None:
        """De klant typt kleine letters; de gebruikersnaam moet daarop matchen.

        Inloggen, wachtwoord-vergeten en de inloglink matchen alle drie exact op
        `username`. Bleef de hoofdletter-schrijfwijze van het klantrecord staan,
        dan kon de klant na deze ene sessie nergens meer in.
        """
        bestaand = Customer.objects.create(
            tenant=self.tenant, name="Naam Van De Bakker", email="Jan@Mail.nl"
        )

        account = activate_signup(
            tenant=self.tenant,
            email="jan@mail.nl",
            first_name="Jan",
            last_name="",
            password="Zeer-Geheim-2026",
        )

        self.assertEqual(account.customer.pk, bestaand.pk)
        self.assertEqual(account.user.username, "jan@mail.nl")
        bestaand.refresh_from_db()
        self.assertEqual(bestaand.email, "jan@mail.nl")
        # De naam die de bakker invoerde blijft staan; alleen de schrijfwijze van
        # het adres is canoniek gemaakt.
        self.assertEqual(bestaand.name, "Naam Van De Bakker")

    def test_login_werkt_na_activeren_op_een_hoofdletter_record(self) -> None:
        Customer.objects.create(tenant=self.tenant, name="Bestaand", email="Jan@Mail.nl")

        activate_signup(
            tenant=self.tenant,
            email="jan@mail.nl",
            first_name="Jan",
            last_name="",
            password="Zeer-Geheim-2026",
        )

        self.assertIsNotNone(authenticate(username="jan@mail.nl", password="Zeer-Geheim-2026"))

    def test_user_elders_met_andere_schrijfwijze_is_fail_closed(self) -> None:
        """De exact-match in create_consumer_account zou hier twee Users maken."""
        User.objects.create_user(username="Elders@Example.com", email="Elders@Example.com")

        with self.assertRaises(ValueError):
            activate_signup(
                tenant=self.tenant,
                email="elders@example.com",
                first_name="Jan",
                last_name="",
                password="Zeer-Geheim-2026",
            )

        self.assertEqual(User.objects.filter(username__iexact="elders@example.com").count(), 1)

    def test_tweede_activatie_faalt_en_maakt_niets_aan(self) -> None:
        activate_signup(
            tenant=self.tenant,
            email="jan@mail.nl",
            first_name="Jan",
            last_name="",
            password="Zeer-Geheim-2026",
        )

        with self.assertRaises(ValueError):
            activate_signup(
                tenant=self.tenant,
                email="jan@mail.nl",
                first_name="Piet",
                last_name="",
                password="Ander-Geheim-2026",
            )

        self.assertEqual(User.objects.filter(username="jan@mail.nl").count(), 1)
        self.assertEqual(CustomerAccount.objects.filter(tenant=self.tenant).count(), 1)

    def test_lege_voornaam_is_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            activate_signup(
                tenant=self.tenant,
                email="jan@mail.nl",
                first_name="   ",
                last_name="de Vries",
                password="Zeer-Geheim-2026",
            )
        self.assertFalse(User.objects.filter(username="jan@mail.nl").exists())

    def test_leeg_adres_is_fail_closed(self) -> None:
        with self.assertRaises(ValueError):
            activate_signup(
                tenant=self.tenant,
                email="",
                first_name="Jan",
                last_name="",
                password="Zeer-Geheim-2026",
            )

    def test_adres_van_een_user_elders_is_fail_closed(self) -> None:
        User.objects.create_user(username="elders@example.com", email="elders@example.com")

        with self.assertRaises(ValueError):
            activate_signup(
                tenant=self.tenant,
                email="elders@example.com",
                first_name="Jan",
                last_name="",
                password="Zeer-Geheim-2026",
            )

    def test_logt_de_aanmaak_en_zet_de_welkomstmail_klaar(self) -> None:
        from core.models import ActivityLog

        account = activate_signup(
            tenant=self.tenant,
            email="jan@mail.nl",
            first_name="Jan",
            last_name="",
            password="Zeer-Geheim-2026",
        )

        self.assertTrue(
            ActivityLog.objects.filter(
                tenant=self.tenant, action="consumer_account_created", target_id=account.pk
            ).exists()
        )
        account.refresh_from_db()
        self.assertIsNotNone(account.consumer_welcome_sent_at)

    def test_klant_van_andere_tenant_wordt_niet_hergebruikt(self) -> None:
        other = Tenant.objects.create(name="Andere Bakker", slug="ander-signup")
        PriceCategory.objects.get_or_create(
            slug="retail", tenant=other, defaults={"name": "Retail"}
        )
        vreemde = Customer.objects.create(tenant=other, name="A", email="gedeeld@example.com")

        account = activate_signup(
            tenant=self.tenant,
            email="gedeeld@example.com",
            first_name="Jan",
            last_name="",
            password="Zeer-Geheim-2026",
        )

        self.assertNotEqual(account.customer.pk, vreemde.pk)
        self.assertEqual(account.customer.tenant, self.tenant)


@override_settings(ROOT_URLCONF="shop.urls")
class SignupWelcomeRedirectTests(FrozenTimeMixin, MadeFlowTestCase):
    """De welkom-modal krijgt alle drie de parameters, ook zonder bestelling."""

    def test_dag_telt_twee_dagen_terug_vanaf_vandaag(self) -> None:
        # FIXED_NOW is een woensdag (weekday 2); twee dagen terug is maandag.
        url = signup_welcome_redirect_url()

        self.assertIn("welkom=1", url)
        self.assertIn("dag=0", url)
        self.assertIn("dagnaam=maandag", url)
