"""Instellingen, tabblad Pagina's in vier talen (BO08T037 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Titels, kopteksten en vragen van de bakker blijven zoals ingevoerd.
"""

from __future__ import annotations

import re

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from pages.models import Page, PageSection, PageSectionItem

TALEN = ("nl", "en", "de", "fr")

LIJST: dict[str, tuple[str, ...]] = {
    "nl": (
        ">+ Pagina toevoegen<",
        ">Nieuwe pagina<",
        ">Laat leeg om automatisch te genereren uit de titel.<",
        ">Content pagina<",
        ">Toon in navigatie<",
        'title="Maak dit de landingspagina"',
        ">Verwijst naar een andere site<",
        "Let op: wijzigen breekt bestaande links.",
        ">Blokken op deze pagina<",
        "Zichtbaar zodra het nieuwe website-thema aanstaat.",
        ">Klein regeltje erboven<",
        ">Knop gaat naar<",
        ">Uitklapvragen<",
        ">Waar je ons vindt<",
        ">Welkom met portret<",
        ">Welkomstfilmpje<",
        ">Portret in het bolletje<",
        ">Blok opslaan<",
        ">Blok toevoegen<",
        'aria-label="Soort blok"',
        'placeholder="Nieuwe vraag"',
    ),
    "en": (
        ">+ Add page<",
        ">New page<",
        ">Leave empty to generate it automatically from the title.<",
        ">Content page<",
        ">Show in navigation<",
        'title="Make this the landing page"',
        ">Points to another site<",
        "Note: changing this breaks existing links.",
        ">Blocks on this page<",
        "Visible as soon as the new website theme is on.",
        ">Small line above<",
        ">Button links to<",
        ">Expandable questions<",
        ">Where to find us<",
        ">Welcome with portrait<",
        ">Welcome video<",
        ">Portrait in the bubble<",
        ">Save block<",
        ">Add block<",
        'aria-label="Block type"',
        'placeholder="New question"',
    ),
    "de": (
        ">+ Seite hinzufügen<",
        ">Neue Seite<",
        ">Leer lassen, um ihn automatisch aus dem Titel zu erzeugen.<",
        ">Inhaltsseite<",
        ">In der Navigation anzeigen<",
        'title="Zur Landingpage machen"',
        ">Verweist auf eine andere Website<",
        "Achtung: Eine Änderung bricht bestehende Links.",
        ">Blöcke auf dieser Seite<",
        "Sichtbar, sobald das neue Website-Design aktiviert ist.",
        ">Kleine Zeile darüber<",
        ">Schaltfläche führt zu<",
        ">Aufklappbare Fragen<",
        ">Wo du uns findest<",
        ">Willkommen mit Porträt<",
        ">Begrüßungsvideo<",
        ">Porträt im Kreis<",
        ">Block speichern<",
        ">Block hinzufügen<",
        'aria-label="Blocktyp"',
        'placeholder="Neue Frage"',
    ),
    "fr": (
        ">+ Ajouter une page<",
        ">Nouvelle page<",
        ">Laissez vide pour le générer automatiquement à partir du titre.<",
        ">Page de contenu<",
        ">Afficher dans la navigation<",
        'title="En faire la page d’atterrissage"',
        ">Renvoie vers un autre site<",
        "Attention : la modifier casse les liens existants.",
        ">Blocs de cette page<",
        "Visible dès que le nouveau thème du site est activé.",
        ">Petite ligne au-dessus<",
        ">Le bouton mène vers<",
        ">Questions dépliables<",
        ">Où nous trouver<",
        ">Bienvenue avec portrait<",
        ">Vidéo de bienvenue<",
        ">Portrait dans la bulle<",
        ">Enregistrer le bloc<",
        ">Ajouter un bloc<",
        'aria-label="Type de bloc"',
        'placeholder="Nouvelle question"',
    ),
}

MELDINGEN = {
    "pagina": {
        "nl": "Pagina niet gevonden.",
        "en": "Page not found.",
        "de": "Seite nicht gefunden.",
        "fr": "Page introuvable.",
    },
    "blok": {
        "nl": "Dat blok bestaat niet.",
        "en": "That block does not exist.",
        "de": "Dieser Block existiert nicht.",
        "fr": "Ce bloc n’existe pas.",
    },
    "item": {
        "nl": "Dat item bestaat niet.",
        "en": "That item does not exist.",
        "de": "Dieses Element existiert nicht.",
        "fr": "Cet élément n’existe pas.",
    },
    "toegevoegd": {
        "nl": "Blok 'Uitklapvragen' toegevoegd.",
        "en": "Block 'Expandable questions' added.",
        "de": "Block „Aufklappbare Fragen“ hinzugefügt.",
        "fr": "Bloc « Questions dépliables » ajouté.",
    },
    "gereserveerd": {
        "nl": 'De slug "privacy" is gereserveerd. Kies een andere.',
        "en": 'The slug "privacy" is reserved. Choose another one.',
        "de": "Der Slug „privacy“ ist reserviert. Wähle einen anderen.",
        "fr": "Le slug « privacy » est réservé. Choisissez-en un autre.",
    },
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenPaginasTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "paginas"})
        pagina = Page.objects.create(
            tenant=self.tenant, title="Over de bakker", slug="over-de-bakker", page_type="content"
        )
        for nummer, soort in enumerate(
            (PageSection.TYPE_VRAGEN, PageSection.TYPE_LOCATIES, PageSection.TYPE_WELKOM)
        ):
            sectie = PageSection.objects.create(
                tenant=self.tenant,
                page=pagina,
                section_type=soort,
                order=nummer,
                heading=f"Eigen kop {nummer}",
            )
            if soort == PageSection.TYPE_VRAGEN:
                PageSectionItem.objects.create(
                    tenant=self.tenant,
                    section=sectie,
                    order=0,
                    title="Eigen vraag",
                    body="Antwoord",
                )
        self.over = pagina

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def test_tab_per_taal(self) -> None:
        for taal, teksten in LIJST.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Over de bakker", html, taal)
            self.assertIn("Eigen vraag", html, taal)
            if taal != "nl":
                for nl in set(LIJST["nl"]) - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_meldingen_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            antwoord = client.post(self.url, {"action": "delete", "page_id": "999999"}, follow=True)
            self.assertIn(MELDINGEN["pagina"][taal], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(
                self.url, {"action": "sectie_delete", "section_id": "999999"}, follow=True
            )
            self.assertIn(MELDINGEN["blok"][taal], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(
                self.url, {"action": "item_delete", "item_id": "999999"}, follow=True
            )
            self.assertIn(MELDINGEN["item"][taal], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(
                self.url,
                {
                    "action": "sectie_create",
                    "page_id": str(self.over.pk),
                    "section_type": PageSection.TYPE_VRAGEN,
                },
                follow=True,
            )
            self.assertIn(
                MELDINGEN["toegevoegd"][taal],
                self._toast(antwoord.content.decode()),
                taal,
            )
            antwoord = client.post(
                self.url,
                {"action": "create", "title": "Beheer", "slug": "privacy", "page_type": "content"},
                follow=True,
            )
            self.assertIn(
                MELDINGEN["gereserveerd"][taal],
                self._toast(antwoord.content.decode()),
                taal,
            )
