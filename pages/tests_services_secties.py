"""Tests voor secties_voor_weergave(): welke blokken de pagina haalt.

Het contract dat hier vastligt: alleen actieve blokken, op volgorde, en een blok
dat MadeFlow zelf zou vullen valt weg als die inhoud er niet is. Anders staat er
een kop "Onze favorieten" boven een lege rij, en dat is erger dan geen kop.
"""

from __future__ import annotations

from decimal import Decimal
from unittest.mock import patch

from core.test_base import AgendaEnBioAanMixin, MadeFlowTestCase
from orders.models import PickupLocation
from pages.models import Page, PageSection, PageSectionItem
from pages.services import (
    heeft_contactblok,
    heeft_heroblok,
    secties_voor_weergave,
    tekst_naar_html,
)
from products.models import Product, ProductPrice


class SectiesVoorWeergaveTest(MadeFlowTestCase):
    """Volgorde, actief-vlag en de terugval bij lege inhoud."""

    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Bakkerij",
            slug="bakkerij-test",
            page_type=Page.TYPE_CONTENT,
        )

    def _blok(self, soort: str = PageSection.TYPE_TEKST, **velden: object) -> PageSection:
        return PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=soort, **velden
        )

    def test_lege_pagina_geeft_een_lege_lijst(self) -> None:
        """De aanroeper valt dan terug op de oude vrije tekst."""
        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_blokken_komen_op_volgorde(self) -> None:
        self._blok(order=2, heading="Tweede")
        self._blok(order=1, heading="Eerste")

        koppen = [blok["sectie"].heading for blok in secties_voor_weergave(self.page)]

        self.assertEqual(koppen, ["Eerste", "Tweede"])

    def test_uitgezet_blok_komt_niet_mee(self) -> None:
        self._blok(heading="Zichtbaar")
        self._blok(heading="Verborgen", is_active=False)

        koppen = [blok["sectie"].heading for blok in secties_voor_weergave(self.page)]

        self.assertEqual(koppen, ["Zichtbaar"])

    def test_blok_van_een_andere_pagina_komt_niet_mee(self) -> None:
        andere = Page.objects.create(
            tenant=self.tenant, title="Ander", slug="ander-test", page_type=Page.TYPE_CONTENT
        )
        PageSection.objects.create(tenant=self.tenant, page=andere, heading="Van de andere")
        self._blok(heading="Van deze")

        koppen = [blok["sectie"].heading for blok in secties_voor_weergave(self.page)]

        self.assertEqual(koppen, ["Van deze"])

    def test_productenblok_valt_weg_zonder_producten(self) -> None:
        self._blok(PageSection.TYPE_PRODUCTEN, heading="Onze favorieten")

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_productenblok_krijgt_de_producten_mee(self) -> None:
        product = Product.objects.create(
            tenant=self.tenant, name="Zuurdesem", is_active=True, is_featured=True
        )
        ProductPrice.objects.create(
            product=product, category=self.price_category, price=Decimal("4.75")
        )
        self._blok(PageSection.TYPE_PRODUCTEN)

        blokken = secties_voor_weergave(self.page)

        self.assertEqual(len(blokken), 1)
        self.assertIn(product, blokken[0]["producten"])

    def test_locatieblok_valt_weg_zonder_locaties(self) -> None:
        self._blok(PageSection.TYPE_LOCATIES)

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_locatieblok_krijgt_de_locaties_mee(self) -> None:
        PickupLocation.objects.create(tenant=self.tenant, name="Winkel", is_active=True)
        self._blok(PageSection.TYPE_LOCATIES)

        blokken = secties_voor_weergave(self.page)

        self.assertEqual([locatie.name for locatie in blokken[0]["locaties"]], ["Winkel"])

    def test_recensieblok_valt_weg_zonder_koppeling(self) -> None:
        self.tenant.google_place_id = ""
        self.tenant.save()
        self._blok(PageSection.TYPE_RECENSIES)

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_recensieblok_valt_weg_als_google_niets_teruggeeft(self) -> None:
        """Een hik bij Google mag geen lege kop op de pagina achterlaten."""
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()
        self._blok(PageSection.TYPE_RECENSIES)
        leeg = {"rating": 0, "review_count": 0, "reviews": []}

        with patch("core.services.google_reviews.get_review_summary", return_value=leeg):
            self.assertEqual(secties_voor_weergave(self.page), [])

    def test_recensieblok_krijgt_score_en_recensies_mee(self) -> None:
        self.tenant.google_place_id = "ChIJtest123"
        self.tenant.save()
        self._blok(PageSection.TYPE_RECENSIES)
        samenvatting = {
            "rating": 4.9,
            "review_count": 127,
            "reviews": [
                {
                    "author_name": "Marieke",
                    "rating": 5,
                    "text": "Heerlijk",
                    "relative_time_description": "3 dagen geleden",
                }
            ],
        }

        with patch("core.services.google_reviews.get_review_summary", return_value=samenvatting):
            blokken = secties_voor_weergave(self.page)

        self.assertEqual(blokken[0]["score"], "4.9")
        self.assertEqual(blokken[0]["aantal"], 127)
        self.assertEqual(blokken[0]["recensies"][0]["name"], "Marieke")

    def test_tekstblok_blijft_ook_zonder_inhoud_staan(self) -> None:
        """Alleen zelfvullende blokken vallen weg; een leeg tekstblok is een keuze."""
        self._blok(PageSection.TYPE_TEKST, heading="Kop zonder tekst")

        self.assertEqual(len(secties_voor_weergave(self.page)), 1)


class TekstNaarHtmlTest(MadeFlowTestCase):
    """Wat de bakker typt wordt opmaak, zonder dat ze tags hoeft te kennen."""

    def test_lege_regel_begint_een_nieuwe_alinea(self) -> None:
        html = tekst_naar_html("Eerste alinea.\n\nTweede alinea.")

        self.assertIn("<p>Eerste alinea.</p>", html)
        self.assertIn("<p>Tweede alinea.</p>", html)

    def test_enkele_regelovergang_wordt_een_afbreking(self) -> None:
        html = tekst_naar_html("Regel een\nRegel twee")

        self.assertIn("<br>", html)
        self.assertEqual(html.count("<p>"), 1)

    def test_lege_invoer_blijft_leeg(self) -> None:
        self.assertEqual(tekst_naar_html("   \n  "), "")

    def test_bestaande_opmaak_blijft_ongewijzigd(self) -> None:
        """Tekst uit de oude vrije-HTML-velden mag niet dubbel verpakt worden."""
        bestaand = "<p>Wij bakken sinds 1926.</p><h2>Ons verhaal</h2>"

        self.assertEqual(tekst_naar_html(bestaand), bestaand)

    def test_getypte_tags_gaan_niet_werken(self) -> None:
        """Wie letterlijk een tag typt krijgt die als tekst te zien, niet als opmaak."""
        html = tekst_naar_html("Kijk: <script>alert(1)</script>")

        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_ampersand_blijft_leesbaar(self) -> None:
        html = tekst_naar_html("Brood & banket")

        self.assertIn("Brood &amp; banket", html)


class HeeftContactblokTest(MadeFlowTestCase):
    """Het contactformulier wordt alleen opgehaald als er een contactblok staat."""

    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant,
            title="Contact",
            slug="contact-test",
            page_type=Page.TYPE_CONTENT,
        )

    def test_zonder_blokken_geen_formulier(self) -> None:
        self.assertFalse(heeft_contactblok([]))

    def test_met_een_contactblok_wel(self) -> None:
        PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_CONTACT
        )

        self.assertTrue(heeft_contactblok(secties_voor_weergave(self.page)))

    def test_andere_blokken_vragen_geen_formulier(self) -> None:
        PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_TEKST
        )

        self.assertFalse(heeft_contactblok(secties_voor_weergave(self.page)))


class AgendablokTest(AgendaEnBioAanMixin, MadeFlowTestCase):
    """Het agendablok leest dezelfde items als de feed van de statische site."""

    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Agenda", slug="agenda-test", page_type=Page.TYPE_CONTENT
        )
        PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=PageSection.TYPE_AGENDA
        )

    def _item(self, **velden: object):  # type: ignore[no-untyped-def]
        from datetime import timedelta

        from django.utils import timezone

        from website_agenda.models import AgendaItem

        gegevens = {
            "tenant": self.tenant,
            "title": "Bakworkshop",
            "date": timezone.localdate() + timedelta(days=7),
            "is_published": True,
        }
        gegevens.update(velden)
        return AgendaItem.objects.create(**gegevens)

    def test_zonder_items_valt_het_blok_weg(self) -> None:
        """Een kop 'Agenda' boven niets is erger dan geen agenda."""
        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_een_komend_item_komt_mee(self) -> None:
        item = self._item()

        blokken = secties_voor_weergave(self.page)

        self.assertEqual(blokken[0]["agenda"], [item])

    def test_wat_geweest_is_komt_niet_mee(self) -> None:
        """Dat hoort in een terugblik, niet in de agenda."""
        from datetime import timedelta

        from django.utils import timezone

        self._item(date=timezone.localdate() - timedelta(days=1))

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_een_verborgen_item_komt_niet_mee(self) -> None:
        self._item(is_published=False)

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_items_staan_op_datum(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        later = self._item(title="Later", date=timezone.localdate() + timedelta(days=30))
        eerder = self._item(title="Eerder", date=timezone.localdate() + timedelta(days=3))

        blokken = secties_voor_weergave(self.page)

        self.assertEqual(blokken[0]["agenda"], [eerder, later])

    def test_de_agenda_van_een_andere_bakkerij_komt_niet_mee(self) -> None:
        from datetime import timedelta

        from django.utils import timezone

        from core.models import Tenant
        from website_agenda.models import AgendaItem

        andere = Tenant.objects.create(name="Andere", slug="andere-ag", domain="andere-ag.nl")
        AgendaItem.objects.create(
            tenant=andere,
            title="Van de buren",
            date=timezone.localdate() + timedelta(days=5),
            is_published=True,
        )
        eigen = self._item(title="Van mij")

        blokken = secties_voor_weergave(self.page)

        self.assertEqual(blokken[0]["agenda"], [eigen])


class HeroblokTest(MadeFlowTestCase):
    """Het openingsbeeld draagt de paginatitel, maar alleen bovenaan."""

    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Bakkerij", slug="hero-test", page_type=Page.TYPE_CONTENT
        )

    def _blok(self, soort: str, order: int = 1) -> PageSection:
        return PageSection.objects.create(
            tenant=self.tenant, page=self.page, section_type=soort, order=order
        )

    def test_hero_bovenaan_draagt_de_titel(self) -> None:
        self._blok(PageSection.TYPE_HERO, order=1)

        self.assertTrue(heeft_heroblok(secties_voor_weergave(self.page)))

    def test_hero_halverwege_telt_niet(self) -> None:
        """Dan is het geen openingsbeeld en hoort de titel gewoon bovenaan."""
        self._blok(PageSection.TYPE_TEKST, order=1)
        self._blok(PageSection.TYPE_HERO, order=2)

        self.assertFalse(heeft_heroblok(secties_voor_weergave(self.page)))

    def test_zonder_blokken_geen_hero(self) -> None:
        self.assertFalse(heeft_heroblok([]))

    def test_een_hero_zonder_foto_valt_niet_weg(self) -> None:
        """Het is geen zelfvullend blok: de bakker bepaalt of hij er staat."""
        self._blok(PageSection.TYPE_HERO, order=1)

        self.assertEqual(len(secties_voor_weergave(self.page)), 1)


class KaartenEnVragenTest(MadeFlowTestCase):
    """Blokken die uit losse items bestaan: een rij kaarten, een lijst vragen."""

    def setUp(self) -> None:
        super().setUp()
        self.page = Page.objects.create(
            tenant=self.tenant, title="Bakkerij", slug="items-test", page_type=Page.TYPE_CONTENT
        )

    def _blok(self, soort: str) -> PageSection:
        return PageSection.objects.create(tenant=self.tenant, page=self.page, section_type=soort)

    def _item(self, sectie: PageSection, titel: str, order: int = 0) -> PageSectionItem:
        return PageSectionItem.objects.create(
            tenant=self.tenant, section=sectie, title=titel, order=order
        )

    def test_kaartenblok_zonder_kaarten_valt_weg(self) -> None:
        """Een rij zonder kaarten is een lege kop."""
        self._blok(PageSection.TYPE_KAARTEN)

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_vragenblok_zonder_vragen_valt_weg(self) -> None:
        self._blok(PageSection.TYPE_VRAGEN)

        self.assertEqual(secties_voor_weergave(self.page), [])

    def test_kaarten_komen_op_volgorde_mee(self) -> None:
        blok = self._blok(PageSection.TYPE_KAARTEN)
        self._item(blok, "Tweede", order=2)
        self._item(blok, "Eerste", order=1)

        blokken = secties_voor_weergave(self.page)

        self.assertEqual([i.title for i in blokken[0]["items"]], ["Eerste", "Tweede"])

    def test_vragen_komen_mee(self) -> None:
        blok = self._blok(PageSection.TYPE_VRAGEN)
        self._item(blok, "Hoe lang van tevoren bestellen?")

        blokken = secties_voor_weergave(self.page)

        self.assertEqual(blokken[0]["items"][0].title, "Hoe lang van tevoren bestellen?")

    def test_items_van_een_ander_blok_komen_niet_mee(self) -> None:
        eerste = self._blok(PageSection.TYPE_KAARTEN)
        tweede = self._blok(PageSection.TYPE_VRAGEN)
        self._item(eerste, "Van de kaarten")
        self._item(tweede, "Van de vragen")

        blokken = secties_voor_weergave(self.page)

        self.assertEqual([i.title for i in blokken[0]["items"]], ["Van de kaarten"])
        self.assertEqual([i.title for i in blokken[1]["items"]], ["Van de vragen"])

    def test_item_van_een_andere_bakkerij_wordt_geweigerd(self) -> None:
        from django.core.exceptions import ValidationError

        from core.models import Tenant

        andere = Tenant.objects.create(name="Andere", slug="andere-it", domain="andere-it.nl")
        blok = self._blok(PageSection.TYPE_KAARTEN)
        item = PageSectionItem(tenant=andere, section=blok, title="Niet van jou")

        with self.assertRaises(ValidationError) as gevangen:
            item.full_clean()

        self.assertIn("section", gevangen.exception.message_dict)

    def test_items_verdwijnen_met_hun_blok(self) -> None:
        blok = self._blok(PageSection.TYPE_KAARTEN)
        self._item(blok, "Verdwijnt mee")

        blok.delete()

        self.assertEqual(PageSectionItem.objects.count(), 0)
