"""Cadeaupagina's: ongeldige link en nieuwsbriefafmelding in de paginataal (49T039, 49T051).

Afmeldpagina met één klik (49T051): tabtitel, kop, uitleg, knoppen en staten uit de catalogus;
de naam van de bakkerij blijft letterlijk. NL woordelijk gelijk.
"""

from __future__ import annotations

from unittest.mock import patch
from urllib.parse import urlencode, urlsplit

from django.conf import settings
from django.core.cache import cache
from django.test import Client
from django.utils import timezone

from branding.models import BrandKit
from core.test_base import TwoTenantTestCase
from customers.models import NewsletterConsent
from customers.services.newsletter_links import make_unsubscribe_url

SCHEDULE = "notifications.services.broadcast_suppression.schedule_broadcast_suppression"

FORMULIER = {
    "nl": (
        "Afmelden bij Bakkerij Zon",
        "Afmelden voor de nieuwsbrief</h1>",
        "Klik op de knop, dan ben je meteen afgemeld.",
        ">Meld mij af</button>",
        "We melden je af.",
        "Toch weer aanmelden",
        "Er ging iets mis bij het afmelden.",
    ),
    "en": (
        "Unsubscribe from Bakkerij Zon",
        "Unsubscribe from the newsletter</h1>",
        "Click the button and you will be unsubscribed straight away.",
        ">Unsubscribe me</button>",
        "We are unsubscribing you.",
        "Subscribe again",
        "Something went wrong while unsubscribing.",
    ),
    "de": ("Abmelden bei Bakkerij Zon", "Vom Newsletter abmelden</h1>", "Wir melden dich ab."),
    "fr": ("Se désabonner de Bakkerij Zon", "Se désabonner de la newsletter</h1>", "Me réabonner"),
}
AFGEMELD = {
    "nl": ("Je bent afgemeld</h1>", "Je bent weer aangemeld</h1>"),
    "en": ("You have been unsubscribed</h1>", "You have subscribed again</h1>"),
    "de": ("Du bist abgemeldet</h1>", "Du bist wieder angemeldet</h1>"),
    "fr": ("Vous êtes désabonné</h1>", "Vous êtes de nouveau abonné</h1>"),
}
ONGELDIG = {
    "nl": (
        "Deze afmeldlink is niet geldig",
        "Deze cadeaulink werkt niet meer",
        "vul je cadeaucode in bij het afrekenen.",
        "Gebruik de afmeldlink uit de nieuwste nieuwsbrief.",
    ),
    "en": (
        "This unsubscribe link is not valid",
        "This gift link no longer works",
        "enter your gift code at checkout.",
        "Use the unsubscribe link in the latest newsletter.",
    ),
    "de": ("Dieser Abmeldelink ist nicht gültig", "Dieser Geschenklink funktioniert nicht mehr"),
    "fr": ("Ce lien de désabonnement n’est pas valide", "Ce lien cadeau ne fonctionne plus"),
}


class CadeauAfmeldenTalenTests(TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        BrandKit.load(self.tenant)
        self.enterContext(patch(SCHEDULE))
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.name = "Bakkerij Zon"
        self.tenant.save()
        cache.clear()
        consent = NewsletterConsent.objects.create(
            tenant=self.tenant,
            email="lezer@example.com",
            status="confirmed",
            confirmed_at=timezone.now(),
            source="test",
            text_version="v1",
        )
        self.url = urlsplit(make_unsubscribe_url(self.tenant, consent.pk)).path

    def browser(self, taal: str) -> Client:
        host = self.tenant.get_shop_domain()
        client = Client(enforce_csrf_checks=True, HTTP_HOST=host, HTTP_ORIGIN=f"https://{host}")
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = taal
        return client

    def test_formulier_en_afgemeld(self) -> None:
        for taal, teksten in FORMULIER.items():
            browser = self.browser(taal)
            html = " ".join(browser.get(self.url, secure=True).content.decode().split())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, html)
            token = browser.cookies["csrftoken"].value
            for action, kop in zip(("unsubscribe", "resubscribe"), AFGEMELD[taal], strict=True):
                response = browser.post(
                    self.url,
                    urlencode({"action": action, "csrfmiddlewaretoken": token}),
                    content_type="application/x-www-form-urlencoded",
                    secure=True,
                )
                self.assertContains(response, kop)

    def test_ongeldige_links(self) -> None:
        for taal, teksten in ONGELDIG.items():
            browser = self.browser(taal)
            html = browser.get("/account/mail/afmelden/nieuwsbrief/onzin/", secure=True)
            html2 = browser.get("/cadeau/doorgeven/onzin/", secure=True)
            tekst_html = " ".join((html.content + html2.content).decode().split())
            for tekst in teksten:
                with self.subTest(taal=taal, tekst=tekst):
                    self.assertIn(tekst, tekst_html)
