"""Tests for account creation CTA in order confirmation email."""

from __future__ import annotations

from decimal import Decimal

from django.contrib.auth.models import User
from django.template.loader import render_to_string
from django.test import TestCase
from django.utils import timezone

from accounts.models import CustomerAccount
from core.models import Tenant
from customers.models import Customer
from notifications.context import build_order_confirmation_context
from orders.models import Order, PickupLocation


class AccountCtaContextTest(TestCase):
    """Test has_account and create_account_url in confirmation context."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.domain_verified = True
        self.tenant.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-04-01",
            fulfilment_type="pickup",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            billing_name="Jan Jansen",
            billing_email="jan@example.com",
        )
        self.order.set_tracking_token()
        self.order.save()

    def test_has_account_false_when_no_account(self) -> None:
        ctx = build_order_confirmation_context(self.order)
        self.assertFalse(ctx["has_account"])

    def test_has_account_true_when_account_exists(self) -> None:
        user = User.objects.create_user(username="jan@example.com", password="pw")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        ctx = build_order_confirmation_context(self.order)
        self.assertTrue(ctx["has_account"])

    def test_create_account_url_contains_tracking_token(self) -> None:
        ctx = build_order_confirmation_context(self.order)
        self.assertIn(str(self.order.tracking_token), ctx["create_account_url"])
        self.assertIn("?account=1", ctx["create_account_url"])

    def test_create_account_url_empty_when_has_account(self) -> None:
        user = User.objects.create_user(username="jan@example.com", password="pw")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        ctx = build_order_confirmation_context(self.order)
        self.assertEqual(ctx["create_account_url"], "")


class AccountCtaTemplateTest(TestCase):
    """Test CTA block visibility in rendered email HTML."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.tenant.name = "Test Bakkerij"
        self.tenant.domain = "testbakkerij.nl"
        self.tenant.domain_verified = True
        self.tenant.save()

        self.customer = Customer.objects.create(
            tenant=self.tenant,
            name="Jan Jansen",
            email="jan@example.com",
        )
        self.location = PickupLocation.objects.create(
            tenant=self.tenant,
            name="Winkel",
            type="shop",
            is_active=True,
        )
        self.order = Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            pickup_location=self.location,
            pickup_date="2026-04-01",
            fulfilment_type="pickup",
            status="processing",
            order_date=timezone.now(),
            total=Decimal("25.00"),
            billing_name="Jan Jansen",
            billing_email="jan@example.com",
        )
        self.order.set_tracking_token()
        self.order.save()

    def test_cta_visible_when_no_account(self) -> None:
        """Gast krijgt 'Maak account aan & wijzig je bestelling' knop met ?account=1 URL.

        Klikken opent de status-pagina met het account-formulier geopend.
        """
        ctx = build_order_confirmation_context(self.order)
        html = render_to_string("emails/order_confirmed_pickup.html", ctx)
        self.assertIn("Maak account aan", html)
        self.assertIn("?account=1", html)
        # Het oude apart Account-aanmaken-blok ('Bewaar je bestelling...') bestaat niet meer.
        self.assertNotIn("Bewaar je bestelling", html)

    def test_cta_hidden_when_has_account(self) -> None:
        """Klant met account krijgt 'Wijzig je bestelling' knop zonder account-belofte."""
        user = User.objects.create_user(username="jan@example.com", password="pw")
        CustomerAccount.objects.create(user=user, customer=self.customer, tenant=self.tenant)
        ctx = build_order_confirmation_context(self.order)
        html = render_to_string("emails/order_confirmed_pickup.html", ctx)
        self.assertNotIn("Maak account aan", html)
        self.assertIn("Wijzig je bestelling", html)


class SignupActivationContextTest(TestCase):
    """build_signup_activation_context: activeer-taal, geen klantnaam, eigen knoptekst."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.tenant.name = "Test Bakkerij"
        self.tenant.save(update_fields=["name"])

    def _context(self) -> dict[str, object]:
        from notifications.context import build_signup_activation_context

        return build_signup_activation_context(
            tenant=self.tenant,
            email="nieuw@example.com",
            activate_url="https://test.example/account/activeren/abc/",
            token_expiry_hours=24,
        )

    def test_onderwerp_en_knop_spreken_over_aanmaken(self) -> None:
        context = self._context()

        self.assertEqual(context["subject"], "Maak je account aan bij Test Bakkerij")
        self.assertEqual(context["cta_text"], "Account aanmaken")
        self.assertTrue(context["is_signup"])
        self.assertFalse(context["is_invite"])

    def test_kent_de_klantnaam_nog_niet(self) -> None:
        context = self._context()

        self.assertEqual(context["voornaam"], "")
        self.assertEqual(context["customer_name"], "")
        self.assertEqual(context["login_email"], "nieuw@example.com")

    def test_mail_toont_de_activatielink_en_geen_wachtwoord_taal(self) -> None:
        html = render_to_string("notifications/account_welcome.html", self._context())

        self.assertIn("https://test.example/account/activeren/abc/", html)
        self.assertIn("Account aanmaken", html)
        self.assertNotIn("Wachtwoord instellen", html)
        self.assertNotIn("af te maken", html)
        self.assertIn("een account is aangevraagd", html)

    def test_bestaande_welkomstmail_houdt_haar_knoptekst(self) -> None:
        """Zonder cta_text in de context blijft de bestaande knop staan."""
        from notifications.context import build_consumer_account_invite_context

        customer = Customer.objects.create(
            tenant=self.tenant, name="Jan Jansen", email="jan-invite@example.com"
        )
        context = build_consumer_account_invite_context(
            tenant=self.tenant,
            customer=customer,
            invite_url="https://test.example/account/aanmaken/abc/",
            token_expiry_hours=24,
        )
        html = render_to_string("notifications/account_welcome.html", context)

        self.assertIn("Wachtwoord instellen", html)
        self.assertIn("Hoi Jan,", html)


class AccountMailInhoudTests(TestCase):
    """Wat de twee account-mails beloven moet bestaan, en niet twee keer staan."""

    def setUp(self) -> None:
        self.tenant = Tenant.objects.get(slug="default")
        self.tenant.name = "Test Bakkerij"
        self.tenant.save(update_fields=["name"])
        self.customer = Customer.objects.create(
            tenant=self.tenant, name="Jan Jansen", email="jan-mail@example.com"
        )
        user = User.objects.create_user(
            username="jan-mail@example.com", email="jan-mail@example.com"
        )
        self.account = CustomerAccount.objects.create(
            user=user, customer=self.customer, tenant=self.tenant
        )

    def _activatiemail(self) -> str:
        from notifications.context import build_signup_activation_context

        ctx = build_signup_activation_context(
            tenant=self.tenant,
            email="nieuw@example.com",
            activate_url="https://test.example/account/activeren/abc/",
            token_expiry_hours=24,
        )
        return render_to_string("notifications/account_welcome.html", ctx)

    def _welkomstmail(self) -> str:
        from notifications.context import build_consumer_welcome_context

        ctx = build_consumer_welcome_context(
            account=self.account,
            reminder_days=[],
            orders_url="https://test.example/account/bestellingen/",
            forgot_pw_url="https://test.example/account/wachtwoord-vergeten/",
        )
        return render_to_string("notifications/account_welcome_consumer.html", ctx)

    def test_activatiemail_belooft_geen_account_dat_nog_niet_bestaat(self) -> None:
        """Voor de klik bestaat er geen account, dus geen inloggegevens tonen."""
        html = self._activatiemail()

        self.assertNotIn("Je accountgegevens", html)
        self.assertNotIn("Inlogpagina", html)

    def test_activatiemail_wijst_naar_de_aanmeldpagina_bij_verval(self) -> None:
        """Wachtwoord-vergeten helpt niet: er is nog geen account om te herstellen."""
        html = self._activatiemail()

        self.assertIn("/account/aanmaken/", html)
        self.assertNotIn("Wachtwoord vergeten", html)

    def test_de_voordelenlijst_staat_maar_in_een_van_de_twee_mails(self) -> None:
        """Anders krijgt de klant dezelfde opsomming twee keer op een dag."""
        self.assertNotIn("Wat kun je met je account?", self._activatiemail())
        self.assertIn("Wat kun je met je account?", self._welkomstmail())

    def test_welkomstmail_belooft_alleen_wat_er_echt_is(self) -> None:
        html = self._welkomstmail()

        self.assertIn("Een vaste bestelling laten terugkomen", html)
        self.assertIn("Je gegevens en e-mailvoorkeuren beheren", html)
        # Het klantportaal heeft geen facturen-pagina.
        self.assertNotIn("Facturen downloaden", html)

    def test_welkomstmail_zonder_bestellingen_stuurt_niet_naar_een_lege_lijst(self) -> None:
        html = self._welkomstmail()

        self.assertIn("Naar je account", html)
        self.assertNotIn("Bekijk je bestellingen", html)
        self.assertIn("een account is aangemaakt", html)

    def test_welkomstmail_na_een_bestelling_wijst_wel_naar_de_bestellingen(self) -> None:
        from decimal import Decimal

        from django.utils import timezone

        Order.objects.create(
            tenant=self.tenant,
            customer=self.customer,
            status="processing",
            order_date=timezone.now(),
            total=Decimal("10.00"),
        )
        html = self._welkomstmail()

        self.assertIn("Bekijk je bestellingen", html)
        self.assertIn("omdat je een bestelling hebt geplaatst", html)

    def test_geen_em_dash_in_de_account_mails(self) -> None:
        for html in (self._activatiemail(), self._welkomstmail()):
            self.assertNotIn("\u2014", html)
