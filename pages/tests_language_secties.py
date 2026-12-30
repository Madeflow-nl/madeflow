"""Vaste teksten van de themablokken op een eigen pagina in vier talen (tekstbatch 44T004)."""

from __future__ import annotations

import re
from datetime import date
from unittest import mock

from django.conf import settings
from django.core.cache import cache
from django.test import Client, override_settings

from core.test_base import AgendaEnBioAanMixin, FrozenTimeMixin, TwoTenantTestCase
from pages.models import Page, PageSection
from website_agenda.models import AgendaItem

EXPECTED = {
    "nl": (
        ">Lees meer<",
        ">Contact<",
        ">Adres<",
        ">Bereikbaar<",
        ">Je naam<",
        ">Je e-mailadres<",
        ">Je bericht<",
        ">Versturen<",
        "We gebruiken je adres alleen om te antwoorden.",
        "<h2>Agenda</h2>",
        ">Meer weten<",
        ">op 3 Google-recensies<",
        ">4,7<",  # recensiecijfer in de notatie van de taal
    ),
    "en": (
        ">Read more<",
        ">Address<",
        ">Get in touch<",
        ">Your name<",
        ">Your email address<",
        ">Your message<",
        ">Send<",
        "We only use your address to reply.",
        "<h2>Events</h2>",
        ">Find out more<",
        ">from 3 Google reviews<",
        ">4.7<",  # recensiecijfer in de notatie van de taal
    ),
    "de": (
        ">Weiterlesen<",
        ">Adresse<",
        ">Erreichbar<",
        ">Dein Name<",
        ">Deine E-Mail-Adresse<",
        ">Deine Nachricht<",
        ">Senden<",
        "Wir verwenden deine Adresse nur, um dir zu antworten.",
        "<h2>Termine</h2>",
        ">Mehr erfahren<",
        ">aus 3 Google-Bewertungen<",
        ">4,7<",  # recensiecijfer in de notatie van de taal
    ),
    "fr": (
        ">En savoir plus<",
        ">Adresse<",
        ">Nous joindre<",
        ">Votre nom<",
        ">Votre adresse e-mail<",
        ">Votre message<",
        ">Envoyer<",
        "Nous utilisons votre adresse uniquement pour vous répondre.",
        "<h2>Agenda</h2>",
        ">sur 3 avis Google<",
        ">4,7<",  # recensiecijfer in de notatie van de taal
    ),
}
SAMENVATTING = {"rating": 4.7, "review_count": 3, "reviews": [{"rating": 5, "text": "Top."}]}


@override_settings(ALLOWED_HOSTS=["*"])
class ThemeSectionLanguageTests(AgendaEnBioAanMixin, FrozenTimeMixin, TwoTenantTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.website_theme_enabled = True
        self.tenant.company_address = "Dorpsstraat 1"
        self.tenant.company_phone = "0381234567"
        self.tenant.google_place_id = "plaats-1"
        self.tenant.save()
        cache.clear()
        page = Page.objects.create(
            tenant=self.tenant,
            title="Over <ons>",
            slug="over-de-bakkerij",
            page_type=Page.TYPE_CONTENT,
            is_active=True,
        )
        blokken = (
            {"section_type": PageSection.TYPE_TEKST, "body": "<p>Tekst.</p>", "link_url": "/a/"},
            {"section_type": PageSection.TYPE_CONTACT},
            {"section_type": PageSection.TYPE_RECENSIES},
            {"section_type": PageSection.TYPE_AGENDA},
        )
        for volgorde, velden in enumerate(blokken):
            PageSection.objects.create(tenant=self.tenant, page=page, order=volgorde, **velden)
        AgendaItem.objects.create(
            tenant=self.tenant,
            title="Proeverij",
            date=date(2026, 6, 1),
            action_url="https://bakkerij.example/proeverij/",
            is_published=True,
        )

    def html(self, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        with mock.patch(
            "core.services.google_reviews.get_review_summary", return_value=SAMENVATTING
        ):
            response = client.get("/over-de-bakkerij/", HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_theme_sections_follow_language(self) -> None:
        for language, texts in EXPECTED.items():
            with self.subTest(language=language):
                html = self.html(language)
                for text in texts:
                    self.assertIn(text, html)
                self.assertNotIn("Over <ons>", html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("de")
        self.assertIn(">Versturen<", html)
        self.assertNotIn(">Senden<", html)
