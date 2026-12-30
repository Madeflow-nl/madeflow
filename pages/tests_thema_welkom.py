"""Tests voor het welkomblok in het website-thema.

Wat hier vastligt: het welkomblok draagt de paginatitel (geen dubbele kop), het bolletje
toont het portret, en alleen met een filmpje komt er een afspeelknop en het script erbij.
"""

from __future__ import annotations

import io
import shutil
import tempfile

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image

from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection

_MEDIA = tempfile.mkdtemp()


def _portret() -> SimpleUploadedFile:
    buf = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buf, format="JPEG")
    return SimpleUploadedFile("jan.jpg", buf.getvalue(), content_type="image/jpeg")


@override_settings(ROOT_URLCONF="shop.urls", MEDIA_ROOT=_MEDIA)
class WelkomBlokWeergaveTest(MadeFlowTestCase):
    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(_MEDIA, ignore_errors=True)
        super().tearDownClass()

    def setUp(self) -> None:
        super().setUp()
        self.tenant.website_theme_enabled = True
        self.tenant.save()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Welkom", slug="welkom-thema", page_type=Page.TYPE_CONTENT
        )
        self.blok = PageSection.objects.create(
            tenant=self.tenant,
            page=self.page,
            section_type=PageSection.TYPE_WELKOM,
            heading="Goede spullen.",
            body="<p>Ik ben Jan.</p>",
            ondertekening="Jan Hoekje",
            portret=_portret(),
        )

    def _html(self) -> str:
        response = self.client.get("/welkom-thema/")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_welkomblok_draagt_de_paginatitel(self) -> None:
        html = self._html()

        self.assertIn('<h1 class="welkom__kop">Goede spullen.</h1>', html)
        self.assertNotIn('<div class="page-kop">', html)

    def test_zonder_filmpje_een_stil_portret_en_geen_script(self) -> None:
        html = self._html()

        self.assertIn("welkom-bolletje--stil", html)
        self.assertNotIn("data-welkom-video", html)
        self.assertNotIn("welkom-video.js", html)

    def test_met_filmpje_een_afspeelknop_en_het_script(self) -> None:
        self.blok.video = SimpleUploadedFile(
            "welkom.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32, content_type="video/mp4"
        )
        self.blok.save()

        html = self._html()

        self.assertIn("data-welkom-video", html)
        self.assertIn('aria-label="Speel het welkomstwoord af van Jan Hoekje, met geluid"', html)
        self.assertIn("welkom-video.js", html)
        self.assertIn("muted", html)

    def test_welkomblok_halverwege_krijgt_een_h2(self) -> None:
        PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_TEKST, order=0
        )
        self.blok.order = 1
        self.blok.body = "<p>Ik ben Jan.</p>"
        self.blok.save()
        PageSection.objects.filter(pk=self.blok.pk).update(order=1)
        PageSection.objects.exclude(pk=self.blok.pk).filter(page=self.page).update(
            body="<p>Eerst dit.</p>"
        )

        html = self._html()

        self.assertIn('<h2 class="welkom__kop">Goede spullen.</h2>', html)
