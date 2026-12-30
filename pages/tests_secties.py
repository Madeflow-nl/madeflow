"""Tests voor PageSection: een pagina is een rij blokken.

Twee dingen liggen hier vast. Een blok hoort bij dezelfde bakkerij als zijn
pagina, anders lekt inhoud naar een andere site. En de omzetting van de oude
vrije HTML mag geen tekst kwijtraken: acht bakkerijen hebben al pagina's.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import ValidationError

from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection


class PageSectionModelTest(MadeFlowTestCase):
    """Volgorde, standaarden en de eigen regels van een blok."""

    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Over ons",
            slug="over-ons-test",
            page_type=Page.TYPE_CONTENT,
        )

    def _blok(self, **velden: Any) -> PageSection:
        return PageSection.objects.create(tenant=self.tenant, page=self.page, **velden)

    def test_blokken_staan_op_volgorde(self) -> None:
        derde = self._blok(order=3, heading="Derde")
        eerste = self._blok(order=1, heading="Eerste")
        tweede = self._blok(order=2, heading="Tweede")

        volgorde = list(PageSection.objects.filter(page=self.page))

        self.assertEqual(volgorde, [eerste, tweede, derde])

    def test_standaardtype_is_tekst(self) -> None:
        self.assertEqual(self._blok().section_type, PageSection.TYPE_TEKST)

    def test_zelfvullende_blokken_zijn_als_zodanig_herkenbaar(self) -> None:
        """Bij deze blokken haalt MadeFlow de inhoud zelf, dus geen tekstvelden."""
        for soort in (
            PageSection.TYPE_PRODUCTEN,
            PageSection.TYPE_LOCATIES,
            PageSection.TYPE_RECENSIES,
            PageSection.TYPE_AGENDA,
        ):
            with self.subTest(soort=soort):
                self.assertTrue(self._blok(section_type=soort).vult_zichzelf)

    def test_tekstblokken_vullen_zichzelf_niet(self) -> None:
        for soort in (
            PageSection.TYPE_TEKST,
            PageSection.TYPE_TEKST_FOTO,
            PageSection.TYPE_CONTACT,
        ):
            with self.subTest(soort=soort):
                self.assertFalse(self._blok(section_type=soort).vult_zichzelf)

    def test_blokken_met_een_foto_zijn_als_zodanig_herkenbaar(self) -> None:
        """Het openingsbeeld toont zijn foto bovenaan, dus hoort hij erbij."""
        for soort in (PageSection.TYPE_HERO, PageSection.TYPE_TEKST_FOTO):
            with self.subTest(soort=soort):
                self.assertTrue(self._blok(section_type=soort).heeft_foto)

    def test_blokken_zonder_foto_vragen_er_niet_om(self) -> None:
        for soort in (
            PageSection.TYPE_TEKST,
            PageSection.TYPE_KAARTEN,
            PageSection.TYPE_PRODUCTEN,
            PageSection.TYPE_CONTACT,
        ):
            with self.subTest(soort=soort):
                self.assertFalse(self._blok(section_type=soort).heeft_foto)

    def test_knop_zonder_bestemming_wordt_geweigerd(self) -> None:
        blok = PageSection(tenant=self.tenant, page=self.page, link_text="Lees meer", link_url="")

        with self.assertRaises(ValidationError) as gevangen:
            blok.full_clean()

        self.assertIn("link_url", gevangen.exception.message_dict)

    def test_blok_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        """Anders staat de tekst van de ene bakkerij op de site van de andere."""
        from core.models import Tenant

        andere = Tenant.objects.create(name="Andere Bakkerij", slug="andere", domain="andere.nl")
        blok = PageSection(tenant=andere, page=self.page, section_type=PageSection.TYPE_TEKST)

        with self.assertRaises(ValidationError) as gevangen:
            blok.full_clean()

        self.assertIn("page", gevangen.exception.message_dict)

    def test_blokken_verdwijnen_met_hun_pagina(self) -> None:
        self._blok(heading="Verdwijnt mee")

        self.page.delete()

        self.assertEqual(PageSection.objects.filter(page_id=self.page.pk).count(), 0)


class ContentNaarSectiesTest(MadeFlowTestCase):
    """De omzetting van vrije HTML naar een eerste tekstblok.

    De migratie zelf draait op historische modellen; hier is dezelfde logica
    nagespeeld op de echte modellen, zodat het contract vastligt: elke pagina
    met inhoud krijgt precies één tekstblok, en Page.content blijft staan.
    """

    def _zet_om(self) -> None:
        for page in Page.objects.exclude(content="").exclude(content=None):
            if PageSection.objects.filter(page=page).exists():
                continue
            PageSection.objects.create(
                tenant=page.tenant,
                page=page,
                section_type=PageSection.TYPE_TEKST,
                order=0,
                body=page.content,
                is_active=True,
            )

    def setUp(self) -> None:
        super().setUp()
        self.met_tekst = Page.objects.create(
            tenant=self.tenant,
            title="Over ons",
            slug="over-ons",
            content="<p>Wij bakken sinds 1926.</p>",
        )
        self.zonder_tekst = Page.objects.create(
            tenant=self.tenant, title="Leeg", slug="leeg", content=""
        )

    def test_pagina_met_tekst_krijgt_een_blok_met_die_tekst(self) -> None:
        self._zet_om()

        blok = PageSection.objects.get(page=self.met_tekst)
        self.assertEqual(blok.body, "<p>Wij bakken sinds 1926.</p>")
        self.assertEqual(blok.section_type, PageSection.TYPE_TEKST)
        self.assertEqual(blok.order, 0)

    def test_lege_pagina_krijgt_geen_blok(self) -> None:
        self._zet_om()

        self.assertFalse(PageSection.objects.filter(page=self.zonder_tekst).exists())

    def test_de_oude_tekst_blijft_staan(self) -> None:
        """Page.content is het vangnet zolang beide paden naast elkaar bestaan."""
        self._zet_om()

        self.met_tekst.refresh_from_db()
        self.assertEqual(self.met_tekst.content, "<p>Wij bakken sinds 1926.</p>")

    def test_tweemaal_omzetten_maakt_geen_dubbele_blokken(self) -> None:
        self._zet_om()
        self._zet_om()

        self.assertEqual(PageSection.objects.filter(page=self.met_tekst).count(), 1)

    def test_het_blok_hoort_bij_dezelfde_bakkerij(self) -> None:
        self._zet_om()

        blok = PageSection.objects.get(page=self.met_tekst)
        self.assertEqual(blok.tenant_id, self.tenant.pk)
