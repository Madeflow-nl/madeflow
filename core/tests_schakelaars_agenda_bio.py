"""De schakelaars voor de website-agenda en de biologische administratie.

Uit betekent dat het onderdeel niet bestaat voor die bakkerij: geen tab, geen feed,
geen pagina, geen menulink en geen achtergrondtaak.
"""

from __future__ import annotations

import datetime as dt
from io import StringIO

from django.core.management import call_command
from django.test import override_settings

from core.models import Tenant
from core.test_base import TwoTenantTestCase
from pages.models import Page, PageSection
from pages.section_labels import section_type_choices
from recipes.models import Ingredient
from sourcing.models import Levering, Supplier
from website_agenda.models import AgendaItem

TAB_URL = "/settings/agenda/"
FEED_URL = "/api/website/agenda/"
BIO_URLS = [
    "/leveringen/massabalans/",
    "/leveringen/massabalans/export.csv",
    "/leveringen/massabalans/export.pdf",
    "/leveringen/trace/",
    "/leveringen/trace/export.pdf",
    "/leveringen/certificaten/",
]


def _aan(tenant: Tenant, veld: str) -> None:
    setattr(tenant, veld, True)
    tenant.save(update_fields=[veld])


def _item(tenant: Tenant, titel: str = "Open dag") -> AgendaItem:
    return AgendaItem.objects.create(tenant=tenant, title=titel, date=dt.date(2030, 6, 6))


@override_settings(ALLOWED_HOSTS=["*"])
class AgendaSchakelaarTests(TwoTenantTestCase):
    def test_standaard_uit(self) -> None:
        self.assertFalse(self.tenant.website_agenda_enabled)
        self.assertFalse(self.other_tenant.website_agenda_enabled)

    def test_uit_heeft_geen_tab_en_geen_link_in_de_zijbalk(self) -> None:
        antwoord = self.client.get(TAB_URL)
        self.assertRedirects(antwoord, "/settings/uitstraling/", fetch_redirect_response=False)
        zijbalk = self.client.get("/settings/uitstraling/").content.decode()
        self.assertNotIn('href="/settings/agenda/"', zijbalk)

    def test_uit_slaat_geen_item_op(self) -> None:
        self.client.post(TAB_URL, {"action": "create", "title": "Burendag", "date": "2030-06-06"})
        self.assertFalse(AgendaItem.objects.filter(tenant=self.tenant).exists())

    def test_aan_toont_de_tab(self) -> None:
        _aan(self.tenant, "website_agenda_enabled")
        self.assertEqual(self.client.get(TAB_URL).status_code, 200)
        zijbalk = self.client.get("/settings/uitstraling/").content.decode()
        self.assertIn('href="/settings/agenda/"', zijbalk)

    def test_feed_bestaat_niet_als_de_schakelaar_uit_staat(self) -> None:
        _item(self.tenant)
        self.client.logout()
        self.assertEqual(self.client.get(FEED_URL).status_code, 404)

    def test_schakelaar_van_de_ene_bakkerij_opent_de_feed_van_de_andere_niet(self) -> None:
        _aan(self.tenant, "website_agenda_enabled")
        _item(self.tenant)
        _item(self.other_tenant, "Van de buren")
        self.client.logout()
        self.assertEqual(self.client.get(FEED_URL).status_code, 200)
        self.assertEqual(self.client.get(FEED_URL, HTTP_HOST=self.OTHER_DOMAIN).status_code, 404)
        # Tegenproef: hetzelfde adres geeft 200 zodra die bakkerij hem zelf aanzet.
        _aan(self.other_tenant, "website_agenda_enabled")
        self.assertEqual(self.client.get(FEED_URL, HTTP_HOST=self.OTHER_DOMAIN).status_code, 200)

    def test_agenda_blok_is_niet_te_kiezen_en_niet_toe_te_voegen_als_de_schakelaar_uit_staat(
        self,
    ) -> None:
        pagina = Page.objects.create(tenant=self.tenant, title="Over ons", slug="over-ons")
        self.assertNotIn(PageSection.TYPE_AGENDA, dict(section_type_choices(self.tenant)))
        self.client.post(
            "/settings/paginas/",
            {"action": "sectie_create", "page_id": pagina.pk, "section_type": "agenda"},
        )
        self.assertFalse(PageSection.objects.for_tenant(self.tenant).exists())

        _aan(self.tenant, "website_agenda_enabled")
        self.assertIn(PageSection.TYPE_AGENDA, dict(section_type_choices(self.tenant)))
        self.client.post(
            "/settings/paginas/",
            {"action": "sectie_create", "page_id": pagina.pk, "section_type": "agenda"},
        )
        self.assertTrue(
            PageSection.objects.for_tenant(self.tenant).filter(section_type="agenda").exists()
        )


class BioSchakelaarTests(TwoTenantTestCase):
    def test_standaard_uit(self) -> None:
        self.assertFalse(self.tenant.organic_admin_enabled)
        self.assertFalse(self.other_tenant.organic_admin_enabled)

    def test_uit_geeft_404_op_elke_pagina(self) -> None:
        for url in BIO_URLS:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_uit_weigert_ook_het_bevriezen_van_een_massabalans(self) -> None:
        antwoord = self.client.post("/leveringen/massabalans/archiveer/", {})
        self.assertEqual(antwoord.status_code, 404)

    def test_aan_opent_de_paginas(self) -> None:
        _aan(self.tenant, "organic_admin_enabled")
        for url in ("/leveringen/massabalans/", "/leveringen/trace/", "/leveringen/certificaten/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_menulinks_alleen_als_de_schakelaar_aan_staat(self) -> None:
        # Massabalans en Trace staan sinds 24 nov 2026 als knoppen op Leveringen, niet in de zijbalk.
        uit = self.client.get("/leveringen/leveranciers/").content.decode()
        uit += self.client.get("/leveringen/wachtrij/").content.decode()
        self.assertNotIn("/leveringen/massabalans/", uit)
        self.assertNotIn("/leveringen/trace/", uit)
        self.assertNotIn("/leveringen/certificaten/", uit)
        _aan(self.tenant, "organic_admin_enabled")
        aan = self.client.get("/leveringen/leveranciers/").content.decode()
        self.assertIn("/leveringen/certificaten/", aan)
        leveringen = self.client.get("/leveringen/wachtrij/").content.decode()
        self.assertIn("/leveringen/massabalans/", leveringen)
        self.assertIn("/leveringen/trace/", leveringen)

    def test_certificaatcontrole_slaat_een_bakkerij_met_de_schakelaar_uit_over(self) -> None:
        _aan(self.other_tenant, "organic_admin_enabled")
        uit = StringIO()
        call_command("check_biocertificaten", stdout=uit)
        self.assertIn(self.other_tenant.slug, uit.getvalue())
        self.assertNotIn(f"{self.tenant.slug}:", uit.getvalue())


class MigratieZetAanBijGebruikTests(TwoTenantTestCase):
    """De migratie mag bij een bakkerij die het onderdeel gebruikt niets laten verdwijnen."""

    def _draai(self) -> None:
        from importlib import import_module

        from django.apps import apps

        migratie = import_module("core.migrations.0108_schakelaars_agenda_en_bio")
        migratie.zet_aan_bij_gebruik(apps, None)
        self.tenant.refresh_from_db()
        self.other_tenant.refresh_from_db()

    def test_agenda_item_zet_alleen_die_bakkerij_aan(self) -> None:
        _item(self.tenant)
        self._draai()
        self.assertTrue(self.tenant.website_agenda_enabled)
        self.assertFalse(self.other_tenant.website_agenda_enabled)
        self.assertFalse(self.tenant.organic_admin_enabled)

    def test_biologisch_ingredient_zet_alleen_die_bakkerij_aan(self) -> None:
        Ingredient.objects.create(tenant=self.other_tenant, name="Bio tarwebloem", is_organic=True)
        Ingredient.objects.create(tenant=self.tenant, name="Gewoon zeezout", is_organic=False)
        self._draai()
        self.assertTrue(self.other_tenant.organic_admin_enabled)
        self.assertFalse(self.tenant.organic_admin_enabled)

    def test_agenda_blok_op_een_pagina_zet_de_agenda_aan(self) -> None:
        pagina = Page.objects.create(tenant=self.tenant, title="Over ons", slug="over-ons")
        PageSection.objects.create(tenant=self.tenant, page=pagina, section_type="agenda", order=1)
        self._draai()
        self.assertTrue(self.tenant.website_agenda_enabled)
        self.assertFalse(self.other_tenant.website_agenda_enabled)

    def test_een_levering_zet_de_biologische_administratie_aan(self) -> None:
        leverancier = Supplier.objects.create(tenant=self.tenant, name="Molen De Hoop")
        Levering.objects.create(
            tenant=self.tenant, supplier=leverancier, leveringsdatum=dt.date(2026, 11, 1)
        )
        self._draai()
        self.assertTrue(self.tenant.organic_admin_enabled)
        self.assertFalse(self.other_tenant.organic_admin_enabled)

    def test_zonder_gebruik_blijft_alles_uit(self) -> None:
        self._draai()
        self.assertFalse(self.tenant.website_agenda_enabled)
        self.assertFalse(self.tenant.organic_admin_enabled)
