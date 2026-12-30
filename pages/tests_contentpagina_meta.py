"""Content-pagina's op de website krijgen canonical, titel en meting.

Aanleiding (23 okt 2026): winkelhoekje.example had geen canonical-tag, de homepage
heette "Winkel Hoekje | Winkel Hoekje" en het themasjabloon laadde geen PostHog.
Oorzaak: de startpagina van die winkel is een content-``Page`` met secties, dus
hij loopt via ``_render_page`` en niet via ``shop.views.homepage``, en
``_render_page`` bouwde zijn context met de hand zonder ``build_meta_context``.
"""

from __future__ import annotations

from django.test import TestCase, override_settings

from core.models import Tenant
from core.test_utils import delete_all_tenants
from pages.models import Page


@override_settings(ALLOWED_HOSTS=["*"])
class ContentpaginaMetaTests(TestCase):
    """De website noemt zichzelf in de canonical en dubbelt de merknaam niet."""

    def setUp(self) -> None:
        delete_all_tenants()
        self.tenant = Tenant.objects.create(
            name="Winkel Hoekje",
            slug="winkelhoekje",
            domain="winkelhoekje.test",
            domain_verified=True,
            hosting_mode=Tenant.HOSTING_MODULE,
            website_op_hoofddomein=True,
            website_theme_enabled=True,
        )

    def _pagina(self, *, slug: str, titel: str, landing: bool = False) -> Page:
        return Page.objects.create(
            tenant=self.tenant,
            slug=slug,
            title=titel,
            is_active=True,
            is_landing=landing,
            meta_description="Goede biologische ingredienten en degelijk bakgereedschap.",
        )

    def _haal(self, pad: str) -> str:
        response = self.client.get(pad, HTTP_HOST="winkelhoekje.test")
        self.assertEqual(response.status_code, 200)
        return response.content.decode()

    def test_startpagina_heeft_een_canonical_naar_het_hoofddomein(self) -> None:
        self._pagina(slug="home", titel="Winkel Hoekje", landing=True)
        content = self._haal("/")
        self.assertIn('<link rel="canonical" href="https://winkelhoekje.test/">', content)

    def test_startpagina_dubbelt_de_merknaam_niet_in_de_titel(self) -> None:
        """De startpagina is het merk; "Winkel Hoekje | Winkel Hoekje" leest als een fout."""
        self._pagina(slug="home", titel="Winkel Hoekje", landing=True)
        content = self._haal("/")
        self.assertNotIn("Winkel Hoekje | Winkel Hoekje", content)
        self.assertIn("<title>", content)

    def test_contentpagina_heeft_canonical_op_zijn_eigen_pad(self) -> None:
        """Een eigen verhaalpagina, geen vaste route zoals /over-ons/ (die heeft al een canonical)."""
        self._pagina(slug="verhaal", titel="Ons verhaal")
        content = self._haal("/verhaal/")
        self.assertIn('<link rel="canonical" href="https://winkelhoekje.test/verhaal/">', content)

    def test_contentpagina_zet_zijn_titel_voor_de_merknaam(self) -> None:
        self._pagina(slug="verhaal", titel="Ons verhaal")
        content = self._haal("/verhaal/")
        self.assertIn("Ons verhaal | Winkel Hoekje", content)

    def test_meta_description_van_de_pagina_blijft_staan(self) -> None:
        self._pagina(slug="verhaal", titel="Ons verhaal")
        content = self._haal("/verhaal/")
        self.assertIn("Goede biologische ingredienten en degelijk bakgereedschap.", content)

    def test_startpagina_met_een_eigen_titel_houdt_die(self) -> None:
        """Alleen een pagina die al zo heet als de bakkerij verliest de suffix."""
        self._pagina(slug="welkom", titel="Welkom in de bakkerij", landing=True)
        content = self._haal("/")
        self.assertIn("Welkom in de bakkerij | Winkel Hoekje", content)

    def test_website_meldt_fouten_van_voor_de_sdk(self) -> None:
        """De Sentry-partial leunt op deze beacon; zonder hem zijn vroege fouten stil."""
        self._pagina(slug="verhaal", titel="Ons verhaal")
        content = self._haal("/verhaal/")
        self.assertIn("/api/js-errors/", content)

    @override_settings(POSTHOG_KEY="phc_test")
    def test_website_laadt_posthog_zodat_er_iets_te_meten_is(self) -> None:
        """Zonder meting weten we niet of de vindbaarheid iets oplevert."""
        self._pagina(slug="verhaal", titel="Ons verhaal")
        content = self._haal("/verhaal/")
        self.assertIn("phc_test", content)

    def test_zonder_posthog_key_laadt_de_website_niets(self) -> None:
        self._pagina(slug="verhaal", titel="Ons verhaal")
        content = self._haal("/verhaal/")
        self.assertNotIn("posthog", content.lower())
