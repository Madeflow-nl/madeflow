"""Tests voor het invoercommando dat een pagina met blokken neerzet.

Dit commando draait straks op een echte omgeving, dus wat hier vastligt: een
onbekende bakkerij wordt geweigerd, twee keer draaien geeft geen dubbele pagina,
en een droogloop schrijft niets weg.
"""

from __future__ import annotations

import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError

from core.test_base import MadeFlowTestCase
from pages.models import Page, PageSection, PageSectionItem

BESCHRIJVING = {
    "titel": "Bakkerij",
    "slug": "bakkerij-import",
    "meta_description": "Ons brood",
    "blokken": [
        {"type": "hero", "kop": "Voor mensen die van brood houden"},
        {
            "type": "kaarten",
            "kop": "Zo kom je aan je brood",
            "items": [
                {"kop": "Bestel vooraf", "tekst": "<p>Twee dagen.</p>"},
                {"kop": "Loop binnen", "tekst": "<p>Donderdag tot zondag.</p>"},
            ],
        },
        {"type": "producten", "kop": "Onze favorieten"},
    ],
}


class ImporteerPaginablokkenTest(MadeFlowTestCase):
    """Het commando zet de pagina en haar blokken neer."""

    def setUp(self) -> None:
        super().setUp()
        self.map = TemporaryDirectory()
        self.bestand = Path(self.map.name) / "pagina.json"
        self.bestand.write_text(json.dumps(BESCHRIJVING))

    def tearDown(self) -> None:
        self.map.cleanup()

    def _draai(self, **extra: object) -> str:
        uit = StringIO()
        call_command(
            "importeer_paginablokken",
            tenant=self.tenant.slug,
            bestand=str(self.bestand),
            stdout=uit,
            **extra,
        )
        return uit.getvalue()

    def test_pagina_wordt_aangemaakt(self) -> None:
        self._draai()

        pagina = Page.objects.get(tenant=self.tenant, slug="bakkerij-import")
        self.assertEqual(pagina.title, "Bakkerij")
        self.assertEqual(pagina.meta_description, "Ons brood")

    def test_blokken_komen_op_volgorde(self) -> None:
        self._draai()

        pagina = Page.objects.get(tenant=self.tenant, slug="bakkerij-import")
        soorten = list(
            PageSection.objects.filter(page=pagina)
            .order_by("order")
            .values_list("section_type", flat=True)
        )
        self.assertEqual(soorten, ["hero", "kaarten", "producten"])

    def test_items_komen_mee(self) -> None:
        self._draai()

        kaarten = PageSection.objects.get(
            page__slug="bakkerij-import", section_type=PageSection.TYPE_KAARTEN
        )
        self.assertEqual(
            list(kaarten.items.values_list("title", flat=True)), ["Bestel vooraf", "Loop binnen"]
        )

    def test_tweemaal_draaien_geeft_geen_dubbele_blokken(self) -> None:
        """Een halve tweede kopie is erger dan opnieuw beginnen."""
        self._draai()
        self._draai()

        pagina = Page.objects.get(tenant=self.tenant, slug="bakkerij-import")
        self.assertEqual(PageSection.objects.filter(page=pagina).count(), 3)
        self.assertEqual(Page.objects.filter(tenant=self.tenant, slug="bakkerij-import").count(), 1)

    def test_droogloop_schrijft_niets_weg(self) -> None:
        uitvoer = self._draai(droogloop=True)

        self.assertFalse(Page.objects.filter(tenant=self.tenant, slug="bakkerij-import").exists())
        self.assertIn("Droogloop", uitvoer)
        self.assertIn("Zo kom je aan je brood", uitvoer)

    def test_onbekende_bakkerij_wordt_geweigerd(self) -> None:
        """Fail-closed: liever stoppen dan de pagina bij de verkeerde neerzetten."""
        with self.assertRaises(CommandError):
            call_command(
                "importeer_paginablokken",
                tenant="bestaat-niet",
                bestand=str(self.bestand),
                stdout=StringIO(),
            )

    def test_ontbrekend_bestand_wordt_geweigerd(self) -> None:
        with self.assertRaises(CommandError):
            call_command(
                "importeer_paginablokken",
                tenant=self.tenant.slug,
                bestand="/bestaat/niet.json",
                stdout=StringIO(),
            )

    def test_de_blokken_horen_bij_de_eigen_bakkerij(self) -> None:
        self._draai()

        for sectie in PageSection.objects.filter(page__slug="bakkerij-import"):
            self.assertEqual(sectie.tenant_id, self.tenant.pk)
        for item in PageSectionItem.objects.all():
            self.assertEqual(item.tenant_id, self.tenant.pk)

    def test_ontbrekende_foto_wordt_gemeld(self) -> None:
        """Liever stoppen dan een pagina met een gat waar een foto hoort."""
        beschrijving = dict(BESCHRIJVING)
        beschrijving["blokken"] = [{"type": "hero", "kop": "Met foto", "foto": "bestaat-niet.webp"}]
        self.bestand.write_text(json.dumps(beschrijving))

        with self.assertRaises(CommandError):
            self._draai(beeldmap=self.map.name)

    def test_fotos_zonder_beeldmap_worden_geweigerd(self) -> None:
        """Anders staat de pagina er zonder foto's en zie je niet waarom."""
        beschrijving = dict(BESCHRIJVING)
        beschrijving["blokken"] = [{"type": "hero", "kop": "Met foto", "foto": "brood.webp"}]
        self.bestand.write_text(json.dumps(beschrijving))

        with self.assertRaises(CommandError) as gevangen:
            self._draai()

        self.assertIn("beeldmap", str(gevangen.exception))

    def test_een_beeldmap_die_niet_bestaat_wordt_geweigerd(self) -> None:
        with self.assertRaises(CommandError):
            self._draai(beeldmap="/bestaat/echt/niet")

    def test_zonder_fotos_is_de_beeldmap_niet_nodig(self) -> None:
        """De testbeschrijving heeft geen foto's, dus dit hoort gewoon te lopen."""
        self._draai()

        self.assertTrue(Page.objects.filter(tenant=self.tenant, slug="bakkerij-import").exists())

    def test_fotos_worden_naast_het_bestand_gevonden(self) -> None:
        """Eén argument volstaat zolang de foto's bij hun beschrijving staan."""
        beelden = Path(self.map.name) / "beelden"
        beelden.mkdir()
        # Een geldige, piepkleine PNG: Django controleert of het echt beeld is.
        (beelden / "brood.png").write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
                "00000049454e44ae426082"
            )
        )
        beschrijving = dict(BESCHRIJVING)
        beschrijving["blokken"] = [{"type": "hero", "kop": "Met foto", "foto": "brood.png"}]
        self.bestand.write_text(json.dumps(beschrijving))

        self._draai()

        sectie = PageSection.objects.get(page__slug="bakkerij-import")
        self.assertTrue(sectie.image)


class ImporteerWinkelHomepageTest(MadeFlowTestCase):
    """Welkomblok met portret en ondertekening, en een pagina die de startpagina wordt."""

    def setUp(self) -> None:
        super().setUp()
        self.map = TemporaryDirectory()
        self.bestand = Path(self.map.name) / "home.json"
        beelden = Path(self.map.name) / "beelden"
        beelden.mkdir()
        (beelden / "jan.png").write_bytes(
            bytes.fromhex(
                "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                "890000000a49444154789c6360000002000100ffff03000006000557bfabd400"
                "00000049454e44ae426082"
            )
        )
        self.bestand.write_text(
            json.dumps(
                {
                    "titel": "Winkel",
                    "slug": "welkom-import",
                    "startpagina": True,
                    "blokken": [
                        {
                            "type": "welkom",
                            "kop": "Goede spullen.",
                            "ondertekening": "Jan Hoekje",
                            "portret": "jan.png",
                        }
                    ],
                }
            )
        )

    def tearDown(self) -> None:
        self.map.cleanup()

    def _draai(self, **extra: object) -> str:
        uit = StringIO()
        call_command(
            "importeer_paginablokken",
            tenant=self.tenant.slug,
            bestand=str(self.bestand),
            stdout=uit,
            **extra,
        )
        return uit.getvalue()

    def test_welkomblok_krijgt_portret_en_ondertekening(self) -> None:
        self._draai()

        sectie = PageSection.objects.get(page__slug="welkom-import")
        self.assertEqual(sectie.ondertekening, "Jan Hoekje")
        self.assertTrue(sectie.portret)

    def test_startpagina_neemt_het_over_van_de_vorige(self) -> None:
        vorige = Page.objects.create(
            tenant=self.tenant, title="Oud", slug="oud-home", is_landing=True
        )

        self._draai()

        vorige.refresh_from_db()
        self.assertFalse(vorige.is_landing)
        self.assertTrue(Page.objects.get(slug="welkom-import").is_landing)

    def test_droogloop_noemt_de_startpagina_en_verandert_niets(self) -> None:
        vorige = Page.objects.create(
            tenant=self.tenant, title="Oud", slug="oud-home-2", is_landing=True
        )

        uit = self._draai(droogloop=True)

        vorige.refresh_from_db()
        self.assertTrue(vorige.is_landing)
        self.assertIn("startpagina", uit)

    def test_het_voorbeeld_in_de_repo_klopt(self) -> None:
        """Het voorbeeldbestand moet met zijn eigen foto's te draaien zijn.

        Een bakkerij kopieert het als begin van haar eigen inrichting; als de
        foto's er niet naast staan of een blok ongeldig is, valt dat hier op.
        """
        from django.conf import settings

        voorbeeld = Path(settings.BASE_DIR) / "pages" / "inrichting" / "voorbeeld-bakkerij.json"

        call_command(
            "importeer_paginablokken",
            tenant=self.tenant.slug,
            bestand=str(voorbeeld),
            stdout=StringIO(),
        )

        pagina = Page.objects.get(tenant=self.tenant, slug="welkom")
        self.assertTrue(pagina.is_landing)
        soorten = list(
            PageSection.objects.filter(page=pagina).values_list("section_type", flat=True)
        )
        self.assertEqual(soorten[0], "welkom")
        welkom = PageSection.objects.get(page=pagina, section_type="welkom")
        self.assertTrue(welkom.image)
        self.assertTrue(welkom.portret)
        self.assertTrue(PageSection.objects.get(page=pagina, section_type="tekst_foto").image)
