"""Welkomblok en kaarten uit de bakkerij in vier talen (tekstbatch 44T005)."""

from __future__ import annotations

import io
import re
import shutil
import tempfile

from django.conf import settings
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from PIL import Image

from branding.models import ShowcaseCard
from core.test_base import TwoTenantTestCase
from pages.models import Page, PageSection

_MEDIA = tempfile.mkdtemp()

WELKOM = {
    "nl": (
        'aria-label="Speel het welkomstwoord af van Jan de Vries, met geluid"',
        "<b>Jan heet je welkom</b>",
        "<span>Klik, dan hoor je Jan</span>",
        ">Naar de winkel<",
        ">Vraag het Jan<",
    ),
    "en": (
        'aria-label="Play the welcome message from Jan de Vries, with sound"',
        "<b>Jan welcomes you</b>",
        "<span>Click to hear Jan</span>",
        ">Go to the shop<",
        ">Ask Jan<",
    ),
    "de": (
        'aria-label="Begrüßung von Jan de Vries mit Ton abspielen"',
        "<b>Jan heißt dich willkommen</b>",
        "<span>Klick, dann hörst du Jan</span>",
        ">Frag Jan<",
    ),
    "fr": (
        'aria-label="Écouter le mot de bienvenue de Jan de Vries, avec le son"',
        "<b>Jan vous souhaite la bienvenue</b>",
        "<span>Cliquez pour écouter Jan</span>",
        ">Demandez à Jan<",
    ),
}
ZONDER_NAAM = {
    "nl": ('"Speel het welkomstwoord af, met geluid"', "<b>Welkom</b>", "hoor je het<"),
    "en": ('"Play the welcome message, with sound"', "<b>Welcome</b>", "Click to hear it<"),
    "de": ('"Begrüßung mit Ton abspielen"', "<b>Willkommen</b>", "dann hörst du es<"),
    "fr": ('"Écouter le mot de bienvenue, avec le son"', "<b>Bienvenue</b>", "pour l’écouter<"),
}
KAARTEN = {
    "nl": ('aria-label="Showcase navigatie"', 'aria-label="Kaart 2"', "Volg ons op Instagram"),
    "en": ('aria-label="Showcase navigation"', 'aria-label="Card 2"', "Follow us on Instagram"),
    "de": ('aria-label="Navigation der Karten"', 'aria-label="Karte 2"', "Folge uns auf Instagram"),
    "fr": ('aria-label="Navigation des cartes"', 'aria-label="Carte 2"', "Suivez-nous sur"),
}


def _bestand(naam: str, video: bool = False) -> SimpleUploadedFile:
    if video:
        inhoud = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32
        return SimpleUploadedFile(naam, inhoud, content_type="video/mp4")
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buf, format="JPEG")
    return SimpleUploadedFile(naam, buf.getvalue(), content_type="image/jpeg")


@override_settings(ALLOWED_HOSTS=["*"], MEDIA_ROOT=_MEDIA)
class WelcomeAndShowcaseLanguageTests(TwoTenantTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        self.tenant.language_pack = "nl_en_de_fr"
        self.tenant.website_theme_enabled = True
        self.tenant.notification_email = "winkel@bakkerij.example"
        self.tenant.social_instagram = "https://instagram.example/bakkerij"
        self.tenant.save()
        cache.clear()
        page = Page.objects.create(
            tenant=self.tenant, title="Welkom", slug="welkom-taal", page_type=Page.TYPE_CONTENT
        )
        self.blok = PageSection.objects.create(
            tenant=self.tenant,
            page=page,
            section_type=PageSection.TYPE_WELKOM,
            heading="Goede spullen.",
            ondertekening="Jan de Vries",
            portret=_bestand("jan.jpg"),
            video=_bestand("jan.mp4", video=True),
            link_url="https://bakkerij.example/winkel/",
        )

    def html(self, path: str, language: str) -> str:
        client = Client()
        client.cookies[settings.LANGUAGE_COOKIE_NAME] = language
        response = client.get(path, HTTP_HOST=self.TENANT_DOMAIN)
        self.assertEqual(response.status_code, 200)
        html = " ".join(response.content.decode().split())
        return re.sub(r"\s*<\s*", "<", re.sub(r"\s*>\s*", ">", html))

    def test_welcome_block_follows_language(self) -> None:
        for language, texts in WELKOM.items():
            with self.subTest(language=language):
                html = self.html("/welkom-taal/", language)
                for text in texts:
                    self.assertIn(text, html)

    def test_welcome_block_without_signature_uses_full_sentences(self) -> None:
        self.blok.ondertekening = ""
        self.blok.save()
        for language, texts in ZONDER_NAAM.items():
            with self.subTest(language=language):
                html = self.html("/welkom-taal/", language)
                for text in texts:
                    self.assertIn(text, html)

    def test_signature_stays_escaped(self) -> None:
        self.blok.ondertekening = "<b>Jan</b> de Vries"
        self.blok.save()
        html = self.html("/welkom-taal/", "en")
        self.assertNotIn("<b>Jan</b> welcomes", html)
        self.assertIn("&lt;b&gt;Jan&lt;/b&gt; welcomes you", html)

    def test_classic_showcase_cards_follow_language(self) -> None:
        self.tenant.website_theme_enabled = False
        self.tenant.save()
        cache.clear()
        for nummer in (1, 2):
            ShowcaseCard.objects.create(
                tenant=self.tenant, image=_bestand(f"kaart{nummer}.jpg"), quote="Vers."
            )
        for language, texts in KAARTEN.items():
            with self.subTest(language=language):
                html = self.html("/", language)
                for text in texts:
                    self.assertIn(text, html)

    def test_dutch_only_tenant_ignores_foreign_cookie(self) -> None:
        self.tenant.language_pack = "nl"
        self.tenant.save()
        cache.clear()
        html = self.html("/welkom-taal/", "fr")
        self.assertIn(">Vraag het Jan<", html)
        self.assertNotIn("Demandez", html)
