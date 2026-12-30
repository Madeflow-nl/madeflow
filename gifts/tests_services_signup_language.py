"""Cadeau-aanmelding: toestemmingszin per taal met eigen versie als bewijs (COMMIT_49T043).

Besluit productowner 2026-11-18 (1a): de zin in de paginataal, elke taal een eigen versie. NL houdt
`hlw-gift-v1` en blijft byte-gelijk; EN/DE/FR hebben een eigen versie. Het bewijs is de versie
op de toestemmingsrij en in de historie: die legt taal en zin vast (`shown_newsletter_text`).
Verandert een vertaling zonder nieuwe versie, dan wordt deze test rood.
"""

from __future__ import annotations

from datetime import timedelta
from urllib.parse import urlencode

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone, translation

from branding.models import BrandKit
from core.test_base import FrozenTimeMixin, TwoTenantTestCase
from customers.models import NewsletterConsent, NewsletterConsentEvent
from gifts.models import GiftCampaign, GiftGrant
from gifts.services.credentials import make_gift_token
from gifts.services.signup import (
    NEWSLETTER_TEXT_VERSIONS,
    confirm_gift_signup,
    newsletter_text_version,
    shown_newsletter_text,
)
from products.models import Product

#: Vastgepind per taal: verandert een vertaling, dan moet de versie van die taal omhoog.
BEWIJS_PER_TAAL = {
    "nl": (
        "hlw-gift-v1",
        "Ja, ik ontvang graag af en toe berichten van {naam}. Afmelden kan in iedere mail.",
    ),
    "en": (
        "hlw-gift-en-2026-11-18",
        "Yes, I would like to receive occasional messages from {naam}. I can unsubscribe in any "
        "email.",
    ),
    "de": (
        "hlw-gift-de-2026-11-18",
        "Ja, ich bekomme gern ab und zu Nachrichten von {naam}. Abmelden kann ich mich in jeder "
        "Mail.",
    ),
    "fr": (
        "hlw-gift-fr-2026-11-18",
        "Oui, je souhaite recevoir de temps en temps des messages de {naam}. Je peux me désabonner "
        "dans chaque e-mail.",
    ),
}
VERSTUURD = {
    "nl": "Kijk in je mail en bevestig je aanmelding. Daarna sturen we je cadeaubroodje.",
    "en": "Check your email and confirm your sign-up. Then we will send you your gift roll.",
    "de": "Schau in deine Mails und bestätige deine Anmeldung.",
    "fr": "Consultez vos e-mails et confirmez votre inscription.",
}
ZONDER_VINK = {
    "nl": "Bevestig je aanmelding.",
    "en": "Confirm your sign-up.",
    "de": "Bestätige deine Anmeldung.",
    "fr": "Confirmez votre inscription.",
}
OPNIEUW = {
    "nl": (
        "Is dit adres bij ons bekend, dan sturen we de mail opnieuw.",
        "Bevestig je mailaanvraag.",
    ),
    "en": ("If we know this address, we will send the email again.", "Confirm your email request."),
    "de": ("Ist uns diese Adresse bekannt", "Bestätige deine Mail-Anfrage."),
    "fr": ("Si cette adresse nous est connue", "Confirmez votre demande d’e-mail."),
}


class CadeauToestemmingTalenTests(FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.save()
        cache.clear()
        product = Product.objects.create(tenant=self.tenant, name="Brood")
        self.campaign = GiftCampaign.objects.create(
            tenant=self.tenant,
            product=product,
            slug="gift",
            name="Cadeau",
            is_active=True,
            issuance_limit=10,
            starts_at=timezone.now(),
            ends_at=timezone.now() + timedelta(days=10),
        )
        self.host = self.tenant.get_shop_domain()
        self.origin = f"https://{self.host}"
        self.enterContext(
            override_settings(
                GIFT_PUBLIC_CAMPAIGNS={
                    self.host: {
                        "tenant_id": self.tenant.pk,
                        "campaign_id": self.campaign.pk,
                        "origins": [self.origin],
                    }
                }
            )
        )

    def browser(self, taal: str) -> Client:
        client = Client(enforce_csrf_checks=True, HTTP_HOST=self.host, HTTP_ORIGIN=self.origin)
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        return client

    def aanmelden(self, taal: str, email: str, **extra: str) -> tuple[Client, str]:
        browser = self.browser(taal)
        pagina = " ".join(browser.get("/cadeau/", secure=True).content.decode().split())
        data = {"email": email, "csrfmiddlewaretoken": browser.cookies["csrftoken"].value, **extra}
        response = browser.post(
            "/cadeau/",
            urlencode(data),
            content_type="application/x-www-form-urlencoded",
            secure=True,
        )
        return browser, pagina + " ".join(response.content.decode().split())

    def test_zin_versie_en_bewijs_per_taal(self) -> None:
        for taal, (versie, zin) in BEWIJS_PER_TAAL.items():
            with self.subTest(taal=taal):
                tekst = zin.format(naam=self.tenant.name)
                email = f"{taal}@example.com"
                _, html = self.aanmelden(taal, email, newsletter_requested="on")
                self.assertIn(tekst, html)
                self.assertIn(VERSTUURD[taal], html)
                consent = NewsletterConsent.objects.get(tenant=self.tenant, email=email)
                self.assertEqual(consent.text_version, versie)
                event = NewsletterConsentEvent.objects.get(consent=consent)
                self.assertEqual(event.text_version, versie)
                self.assertEqual(NEWSLETTER_TEXT_VERSIONS[taal], versie)
                self.assertEqual(shown_newsletter_text(self.tenant, versie), (taal, tekst))

    def test_klik_bevestigt_de_versie_van_de_aanmelding(self) -> None:
        self.aanmelden("fr", "lea@example.com", newsletter_requested="on")
        grant = GiftGrant.objects.get(tenant=self.tenant, email="lea@example.com")
        token = make_gift_token(self.tenant, grant.pk, purpose="confirm")
        # De bevestigklik komt uit een Duitse browser; het bewijs blijft de Franse zin.
        with translation.override("de"):
            self.assertTrue(confirm_gift_signup(self.tenant, token))
        consent = NewsletterConsent.objects.get(tenant=self.tenant, email="lea@example.com")
        self.assertEqual(consent.status, NewsletterConsent.Status.CONFIRMED)
        self.assertEqual(consent.text_version, NEWSLETTER_TEXT_VERSIONS["fr"])
        versies = NewsletterConsentEvent.objects.filter(consent=consent).values_list(
            "text_version", flat=True
        )
        self.assertEqual(set(versies), {NEWSLETTER_TEXT_VERSIONS["fr"]})

    def test_versie_volgt_de_getoonde_taal(self) -> None:
        for taal, (versie, _) in BEWIJS_PER_TAAL.items():
            with self.subTest(taal=taal), translation.override(taal):
                self.assertEqual(newsletter_text_version(), versie)
        with translation.override("es"):
            self.assertEqual(newsletter_text_version(), "hlw-gift-v1")

    def test_onbekende_taal_is_nl_met_nl_versie(self) -> None:
        _, html = self.aanmelden("es", "ana@example.com", newsletter_requested="on")
        self.assertIn(BEWIJS_PER_TAAL["nl"][1].format(naam=self.tenant.name), html)
        consent = NewsletterConsent.objects.get(tenant=self.tenant, email="ana@example.com")
        self.assertEqual(consent.text_version, "hlw-gift-v1")

    def test_meldingen_zonder_vink_en_opnieuw(self) -> None:
        for taal, melding in ZONDER_VINK.items():
            with self.subTest(taal=taal):
                cache.clear()  # de limiet per minuut telt de vier talen samen
                _, html = self.aanmelden(taal, f"x-{taal}@example.com")
                self.assertIn(melding, html)
                browser = self.browser(taal)
                browser.get("/cadeau/opnieuw/", secure=True)
                csrf = browser.cookies["csrftoken"].value
                base = {"email": "onbekend@example.com", "csrfmiddlewaretoken": csrf}
                base["request_id"] = "8f0f5a4e-7a3c-4f1b-9d55-2c1b6b1e9a10"
                zonder = browser.post(
                    "/cadeau/opnieuw/",
                    urlencode(base),
                    content_type="application/x-www-form-urlencoded",
                    secure=True,
                )
                met = browser.post(
                    "/cadeau/opnieuw/",
                    urlencode({**base, "resend_requested": "on"}),
                    content_type="application/x-www-form-urlencoded",
                    secure=True,
                )
                tekst = " ".join((zonder.content + met.content).decode().split())
                for deel in OPNIEUW[taal]:
                    self.assertIn(deel, tekst)
        self.assertFalse(NewsletterConsent.objects.filter(email__startswith="x-").exists())
