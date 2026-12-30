"""Instellingen, tabblad Uitstraling in vier talen (BO08T025 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Namen van lettertypen en voorbeeldproducten in de preview blijven staan.
"""

from __future__ import annotations

import re

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

KLEUREN = {
    "nl": (
        ">Merkkleur<",
        ">Accentkleur<",
        'title="Goud"',
        'title="Bordeaux"',
        'title="Klik om kleur te kiezen"',
        "Voer een geldige kleurcode in, bijv. #c9a961",
        ">Webshop-kleuren<",
        ">Webshop-achtergrond<",
        ">Tile-kleur (productkaart)<",
        'placeholder="Automatisch afgeleid"',
        'aria-label="Voorbeeld webshop"',
        ">Lettertype<",
        "De tekstkleur kantelt vanzelf mee",
    ),
    "en": (
        ">Brand colour<",
        ">Accent colour<",
        'title="Gold"',
        'title="Burgundy"',
        'title="Click to choose a colour"',
        "Enter a valid colour code, e.g. #c9a961",
        ">Online shop colours<",
        ">Online shop background<",
        ">Tile colour (product card)<",
        'placeholder="Derived automatically"',
        'aria-label="Online shop preview"',
        ">Font<",
        "The text colour switches along automatically",
    ),
    "de": (
        ">Markenfarbe<",
        ">Akzentfarbe<",
        'title="Gold"',
        'title="Bordeaux"',
        'title="Klicken, um eine Farbe zu wählen"',
        "Gib einen gültigen Farbcode ein, z. B. #c9a961",
        ">Farben des Onlineshops<",
        ">Hintergrund des Onlineshops<",
        ">Kachelfarbe (Produktkarte)<",
        'placeholder="Automatisch abgeleitet"',
        'aria-label="Vorschau des Onlineshops"',
        ">Schriftart<",
        "Die Textfarbe wechselt automatisch mit",
    ),
    "fr": (
        ">Couleur de la marque<",
        ">Couleur d’accent<",
        'title="Or"',
        'title="Bordeaux"',
        'title="Cliquez pour choisir une couleur"',
        "Saisissez un code couleur valide, par ex. #c9a961",
        ">Couleurs de la boutique en ligne<",
        ">Arrière-plan de la boutique en ligne<",
        ">Couleur de la vignette (carte produit)<",
        'placeholder="Déduite automatiquement"',
        'aria-label="Aperçu de la boutique en ligne"',
        ">Police<",
        "La couleur du texte s’adapte automatiquement",
    ),
}
NEDERLANDS = (
    ">Merkkleur<",
    ">Accentkleur<",
    'title="Goud"',
    'title="Klik om kleur te kiezen"',
    "Voer een geldige kleurcode in",
    ">Webshop-kleuren<",
    ">Webshop-achtergrond<",
    ">Tile-kleur (productkaart)<",
    'placeholder="Automatisch afgeleid"',
    'aria-label="Voorbeeld webshop"',
    ">Lettertype<",
    "De tekstkleur kantelt vanzelf mee",
)


BEELD = {
    "nl": (
        ">Hero afbeelding<",
        "Achtergrondafbeelding voor de hero sectie",
        ">Waar staat de titel<",
        "Tekst op de foto",
        "Tekst onder de foto",
        "Op een lichte foto vallen witte letters weg",
        "Bedankpagina's (webshop + kassa)",
        ">Bedank-filmpje (webshop + kassa)<",
        "mp4, webm of gif, kort en luchtig",
        ">Reviewlink<",
        "Leeg = geen review-knop op de bedankpagina",
        ">Draaien<",
    ),
    "en": (
        ">Hero image<",
        "Background image for the hero section",
        ">Where the title goes<",
        "Text on the photo",
        "Text below the photo",
        "White letters disappear on a light photo",
        "Thank-you pages (online shop + till)",
        ">Thank-you clip (online shop + till)<",
        "mp4, webm or gif, short and light",
        ">Review link<",
        "Empty = no review button on the thank-you page",
        ">Rotate<",
    ),
    "de": (
        ">Hero-Bild<",
        "Hintergrundbild für den Hero-Bereich",
        ">Wo der Titel steht<",
        "Text auf dem Foto",
        "Text unter dem Foto",
        "Auf einem hellen Foto gehen weiße Buchstaben unter",
        "Dankeseiten (Onlineshop + Kasse)",
        ">Dankes-Clip (Onlineshop + Kasse)<",
        "mp4, webm oder gif, kurz und locker",
        ">Bewertungslink<",
        "Leer = keine Bewertungsschaltfläche auf der Dankeseite",
        ">Drehen<",
    ),
    "fr": (
        ">Image principale<",
        "Image d’arrière-plan de la section principale",
        ">Emplacement du titre<",
        "Texte sur la photo",
        "Texte sous la photo",
        "Sur une photo claire, les lettres blanches disparaissent",
        "Pages de remerciement (boutique en ligne + caisse)",
        ">Clip de remerciement (boutique en ligne + caisse)<",
        "mp4, webm ou gif, court et léger",
        ">Lien d’avis<",
        "Vide = aucun bouton d’avis sur la page de remerciement",
        ">Pivoter<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenUitstralingTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "uitstraling"})

    def _html(self, taal: str) -> str:
        html = self.pagina(taal, self.url)
        return re.sub(r"<!--.*?-->", "", html, flags=re.S)

    def test_kleuren_en_lettertype_per_taal(self) -> None:
        for taal, teksten in KLEUREN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Ambachtelijk", html, taal)
            if taal != "nl":
                for nl in NEDERLANDS:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_beeld_en_bedankpagina_per_taal(self) -> None:
        for taal, teksten in BEELD.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in BEELD["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))
