"""Gasttaal veilig naar een nieuw klantprofiel bij account aanmaken (COMMIT_29)."""

from __future__ import annotations

import re

from django.conf import settings
from django.contrib.auth.models import User
from django.core import mail, signing
from django.core.cache import cache
from django.test import Client

from accounts.models import CustomerAccount
from accounts.services import create_consumer_account
from accounts.services.consumer_signup import (
    SIGNUP_SALT,
    SIGNUP_SCOPE,
    activate_signup,
    load_signup_context,
    make_signup_token,
)
from core.test_base import TwoTenantTestCase
from customers.models import Customer

WACHTWOORD = "TestWachtwoord123!"


def _mail_html() -> str:
    """HTML-deel van de laatst verstuurde mail."""
    alternatives = mail.outbox[-1].alternatives  # type: ignore[union-attr]
    return str(alternatives[0][0])


class SignupLanguageTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()

    def request_link(self, email: str, language: str) -> str:
        """Vraag als gast in `language` een link aan en geef het activatiepad terug."""
        guest = Client()
        guest.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        mail.outbox.clear()
        response = guest.post("/account/aanmaken/", {"email": email}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        body = _mail_html()
        match = re.search(r"/account/activeren/[^/\"'\s]+/", body)
        assert match is not None
        return match.group(0)

    def activate(self, path: str, client: Client | None = None) -> Client:
        """Activeer op een ander apparaat zonder taalcookie."""
        device = client or Client()
        response = device.post(
            path,
            {
                "first_name": "Louise",
                "last_name": "Martin",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(response.status_code, 302)
        return device

    def klant_record(self, email: str) -> Customer:
        customer: Customer = Customer.objects.for_tenant(self.tenant).get(email=email)
        return customer

    def test_french_signup_activated_elsewhere_lands_in_profile_and_login(self) -> None:
        device = self.activate(self.request_link("louise@example.com", "fr"))
        self.assertEqual(self.klant_record("louise@example.com").language_preference, "fr")
        # Ingelogd telt de opgeslagen voorkeur, niet het apparaat of een gastcookie.
        device.cookies[settings.LANGUAGE_COOKIE_NAME] = "en"
        page = device.get("/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertContains(page, '<html lang="fr">')

    def test_token_keeps_scope_salt_and_tenant_check(self) -> None:
        token = make_signup_token(self.tenant, "Louise@Example.com", "fr")
        data = signing.loads(token, salt=SIGNUP_SALT)
        self.assertEqual(
            data,
            {
                "scope": SIGNUP_SCOPE,
                "email": "louise@example.com",
                "tenant": self.tenant.pk,
                "language": "fr",
            },
        )
        self.assertIsNone(load_signup_context(token, self.other_tenant))
        with self.assertRaises(signing.BadSignature):
            signing.loads(token, salt="consumer-invite")

    def test_bakery_default_and_unreleased_languages_are_not_carried(self) -> None:
        for language in ("nl", "xx", "", "fr-fr<script>"):
            with self.subTest(language=language):
                token = make_signup_token(self.tenant, "a@example.com", language)
                self.assertNotIn("language", signing.loads(token, salt=SIGNUP_SALT))
        # NL-only bakkerij: een Franse gast krijgt geen voorkeur mee.
        token = make_signup_token(self.other_tenant, "a@example.com", "fr")
        self.assertNotIn("language", signing.loads(token, salt=SIGNUP_SALT))

    def test_legacy_or_tampered_language_falls_back_to_bakery_language(self) -> None:
        for extra in ({}, {"language": "xx"}, {"language": 7}):
            with self.subTest(extra=extra):
                payload = {
                    "scope": SIGNUP_SCOPE,
                    "email": "oud@example.com",
                    "tenant": self.tenant.pk,
                }
                token = signing.dumps({**payload, **extra}, salt=SIGNUP_SALT)
                context = load_signup_context(token, self.tenant)
                assert context is not None
                self.assertEqual((context.email, context.language), ("oud@example.com", ""))
        self.activate(f"/account/activeren/{token}/")
        self.assertEqual(self.klant_record("oud@example.com").language_preference, "")

    def test_language_withdrawn_before_activation_is_not_written(self) -> None:
        path = self.request_link("louise@example.com", "fr")
        self.tenant.language_pack = "nl"
        self.tenant.save(update_fields=["language_pack"])
        cache.clear()
        self.activate(path)
        self.assertEqual(self.klant_record("louise@example.com").language_preference, "")

    def test_existing_customer_record_is_not_changed_by_email_alone(self) -> None:
        existing = Customer.objects.create(
            tenant=self.tenant,
            name="Gast met bestellingen",
            email="gast@example.com",
            price_category=self.price_category,
        )
        self.activate(self.request_link("gast@example.com", "de"))
        existing.refresh_from_db()
        self.assertEqual(existing.language_preference, "")
        self.assertTrue(CustomerAccount.objects.filter(customer=existing).exists())

    def test_existing_german_customer_keeps_language_on_signup_and_login(self) -> None:
        klant = Customer.objects.create(
            tenant=self.tenant,
            name="Anna",
            email="anna@example.com",
            price_category=self.price_category,
        )
        Customer.objects.filter(pk=klant.pk).update(language_preference="de")
        account = create_consumer_account(customer=klant, password=WACHTWOORD, tenant=self.tenant)
        # Een nieuwe aanvraag in het Frans stuurt de herstellink en wijzigt niets.
        self.request_link_or_reset("anna@example.com", "fr")
        klant.refresh_from_db()
        self.assertEqual(klant.language_preference, "de")
        device = Client()
        device.cookies[settings.LANGUAGE_COOKIE_NAME] = "fr"
        device.force_login(account.user)
        self.assertContains(device.get("/", HTTP_HOST=self.TENANT_DOMAIN), '<html lang="de">')

    def request_link_or_reset(self, email: str, language: str) -> None:
        guest = Client()
        guest.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        mail.outbox.clear()
        guest.post("/account/aanmaken/", {"email": email}, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(len(mail.outbox), 1)
        self.assertNotIn("/account/activeren/", _mail_html())

    def test_repeated_activation_and_foreign_address_write_nothing(self) -> None:
        path = self.request_link("louise@example.com", "fr")
        self.activate(path)
        second = Client().post(
            path,
            {
                "first_name": "Ander",
                "last_name": "",
                "new_password1": WACHTWOORD,
                "new_password2": WACHTWOORD,
            },
            HTTP_HOST=self.TENANT_DOMAIN,
        )
        self.assertEqual(second.status_code, 400)
        self.assertEqual(self.klant_record("louise@example.com").language_preference, "fr")
        # Een adres dat elders al een gebruiker is: fail-closed, geen klantrecord, geen taal.
        User.objects.create_user(username="elders@example.com", password=WACHTWOORD)
        with self.assertRaises(ValueError):
            activate_signup(
                tenant=self.tenant,
                email="elders@example.com",
                first_name="Elders",
                last_name="",
                password=WACHTWOORD,
                language="fr",
            )
        self.assertFalse(
            Customer.objects.filter(email="elders@example.com", language_preference="fr").exists()
        )
