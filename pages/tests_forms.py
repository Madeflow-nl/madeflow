"""Dedicated form tests for pages forms."""

from __future__ import annotations

from core.test_base import MadeFlowTestCase
from pages.forms import ItemActionForm, ItemCreateForm, ItemReorderForm, ItemUpdateForm

from .forms import (
    PaginaActionForm,
    PaginaCreateForm,
    PaginaReorderForm,
    PaginaUpdateForm,
    SectieActionForm,
    SectieCreateForm,
    SectieReorderForm,
    SectieUpdateForm,
)


class PaginaActionFormTests(MadeFlowTestCase):
    def test_valid_integer_page_id(self) -> None:
        form = PaginaActionForm({"page_id": "9"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data["page_id"], 9)

    def test_invalid_missing_page_id(self) -> None:
        form = PaginaActionForm({}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class PaginaReorderFormTests(MadeFlowTestCase):
    def test_valid_up_direction(self) -> None:
        form = PaginaReorderForm({"page_id": "4", "direction": "up"}, tenant=self.tenant)
        self.assertTrue(form.is_valid())

    def test_invalid_unknown_direction(self) -> None:
        form = PaginaReorderForm({"page_id": "4", "direction": "sideways"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class PaginaCreateFormTests(MadeFlowTestCase):
    def test_valid_data(self) -> None:
        form = PaginaCreateForm(
            {"title": "Test Pagina", "slug": "test-pagina", "page_type": "content"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())

    def test_reserved_slug_rejected(self) -> None:
        form = PaginaCreateForm(
            {"title": "Login", "slug": "login", "page_type": "content"},
            tenant=self.tenant,
        )
        self.assertFalse(form.is_valid())
        self.assertIn("slug", form.errors)


class PaginaUpdateFormTests(MadeFlowTestCase):
    def test_valid_data(self) -> None:
        form = PaginaUpdateForm(
            {"page_id": "1", "title": "Updated", "slug": "updated"},
            tenant=self.tenant,
        )
        self.assertTrue(form.is_valid())

    def test_invalid_missing_page_id(self) -> None:
        form = PaginaUpdateForm({"title": "X"}, tenant=self.tenant)
        self.assertFalse(form.is_valid())


class SectieCreateFormTests(MadeFlowTestCase):
    """Toevoegen vraagt alleen om een pagina en een soort blok."""

    def test_geldige_invoer(self) -> None:
        form = SectieCreateForm({"page_id": "1", "section_type": "tekst_foto"}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_onbekend_bloktype_wordt_geweigerd(self) -> None:
        form = SectieCreateForm({"page_id": "1", "section_type": "raket"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("section_type", form.errors)

    def test_zonder_pagina_geen_blok(self) -> None:
        form = SectieCreateForm({"section_type": "tekst"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("page_id", form.errors)


class SectieUpdateFormTests(MadeFlowTestCase):
    """De inhoud van een blok, met de knop-regel als buitendeur."""

    def test_geldige_invoer(self) -> None:
        form = SectieUpdateForm(
            {"section_id": "1", "heading": "Brood is om te delen", "body": "<p>Hallo</p>"},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_lege_velden_zijn_toegestaan(self) -> None:
        """Een blok mag leeg blijven terwijl de bakker nog aan het schrijven is."""
        form = SectieUpdateForm({"section_id": "1"}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_knoptekst_zonder_bestemming_wordt_geweigerd(self) -> None:
        form = SectieUpdateForm({"section_id": "1", "link_text": "Lees meer"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("link_url", form.errors)

    def test_bestemming_zonder_knoptekst_mag(self) -> None:
        """Dan valt het template terug op een standaardtekst."""
        form = SectieUpdateForm(
            {"section_id": "1", "link_url": "https://voorbeeld.nl/"}, tenant=self.tenant
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_scripttags_in_de_tekst_worden_geschoond(self) -> None:
        form = SectieUpdateForm(
            {"section_id": "1", "body": "<p>Hoi</p><script>alert(1)</script>"},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertNotIn("<script>", form.cleaned_data["body"])

    def test_los_getypte_tekst_wordt_alineas(self) -> None:
        """De bakker typt gewoon; het formulier maakt er opmaak van."""
        form = SectieUpdateForm(
            {"section_id": "1", "body": "Eerste alinea.\n\nTweede alinea."},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIn("<p>Eerste alinea.</p>", form.cleaned_data["body"])
        self.assertIn("<p>Tweede alinea.</p>", form.cleaned_data["body"])

    def test_bestaande_opmaak_wordt_niet_dubbel_verpakt(self) -> None:
        form = SectieUpdateForm(
            {"section_id": "1", "body": "<p>Wij bakken sinds 1926.</p>"}, tenant=self.tenant
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["body"], "<p>Wij bakken sinds 1926.</p>")

    def test_zonder_blok_id_geen_wijziging(self) -> None:
        form = SectieUpdateForm({"heading": "X"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("section_id", form.errors)


class SectieActionFormTests(MadeFlowTestCase):
    """Verwijderen en aan/uit vragen alleen een id."""

    def test_geldig_id(self) -> None:
        self.assertTrue(SectieActionForm({"section_id": "1"}, tenant=self.tenant).is_valid())

    def test_zonder_id_ongeldig(self) -> None:
        self.assertFalse(SectieActionForm({}, tenant=self.tenant).is_valid())


class SectieReorderFormTests(MadeFlowTestCase):
    """Verplaatsen kan alleen omhoog of omlaag."""

    def test_omhoog_en_omlaag_zijn_geldig(self) -> None:
        for richting in ("up", "down"):
            with self.subTest(richting=richting):
                form = SectieReorderForm(
                    {"section_id": "1", "direction": richting}, tenant=self.tenant
                )
                self.assertTrue(form.is_valid(), form.errors)

    def test_andere_richting_wordt_geweigerd(self) -> None:
        form = SectieReorderForm({"section_id": "1", "direction": "schuin"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("direction", form.errors)


class ItemCreateFormTests(MadeFlowTestCase):
    """Toevoegen vraagt om een blok en een kop."""

    def test_geldige_invoer(self) -> None:
        form = ItemCreateForm({"section_id": "1", "title": "Bestel vooraf"}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_zonder_kop_ongeldig(self) -> None:
        form = ItemCreateForm({"section_id": "1"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)


class ItemUpdateFormTests(MadeFlowTestCase):
    """De inhoud van een kaart of vraag, met dezelfde regels als een blok."""

    def test_geldige_invoer(self) -> None:
        form = ItemUpdateForm(
            {"item_id": "1", "title": "Bestel vooraf", "body": "Twee dagen van tevoren."},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)

    def test_los_getypte_tekst_wordt_alineas(self) -> None:
        form = ItemUpdateForm(
            {"item_id": "1", "title": "Vraag", "body": "Eerste.\n\nTweede."},
            tenant=self.tenant,
        )

        self.assertTrue(form.is_valid(), form.errors)
        self.assertIn("<p>Eerste.</p>", form.cleaned_data["body"])

    def test_linktekst_zonder_bestemming_wordt_geweigerd(self) -> None:
        form = ItemUpdateForm(
            {"item_id": "1", "title": "Kaart", "link_text": "Lees meer"}, tenant=self.tenant
        )

        self.assertFalse(form.is_valid())
        self.assertIn("link_url", form.errors)

    def test_zonder_kop_ongeldig(self) -> None:
        form = ItemUpdateForm({"item_id": "1"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
        self.assertIn("title", form.errors)


class ItemActionFormTests(MadeFlowTestCase):
    def test_geldig_id(self) -> None:
        self.assertTrue(ItemActionForm({"item_id": "1"}, tenant=self.tenant).is_valid())

    def test_zonder_id_ongeldig(self) -> None:
        self.assertFalse(ItemActionForm({}, tenant=self.tenant).is_valid())


class ItemReorderFormTests(MadeFlowTestCase):
    def test_omhoog_geldig(self) -> None:
        form = ItemReorderForm({"item_id": "1", "direction": "up"}, tenant=self.tenant)

        self.assertTrue(form.is_valid(), form.errors)

    def test_andere_richting_geweigerd(self) -> None:
        form = ItemReorderForm({"item_id": "1", "direction": "schuin"}, tenant=self.tenant)

        self.assertFalse(form.is_valid())
