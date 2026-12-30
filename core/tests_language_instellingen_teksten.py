"""Instellingen, tabblad Teksten in vier talen (BO08T029 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Wat de bakker zelf invult (kaarttekst, onderschrift) blijft zoals ingevoerd.
"""

from __future__ import annotations

import re
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from PIL import Image

from branding.models import ShowcaseCard
from orders.tests_language_hulp import BestellingTaalTestCase

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Bestelpagina<",
        ">Welkomstgroet<",
        "Cursieve openingszin, groot weergegeven.",
        ">Hero titel<",
        ">Foto-onderschrift<",
        ">Naam van de bakker<",
        ">Tip van de bakker tonen<",
        "Na 'Mijn naam is' en je naam. Leeg = de zin in het voorbeeld.",
        ">Backoffice branding<",
        ">Annuleringstekst<",
        ">2/4 kaarten<",
        'title="Omhoog"',
        'title="Omlaag"',
        ">Ondertekening<",
        ">Kaart toevoegen<",
        "Max 5 MB. Wordt automatisch verkleind naar max 800px.",
    ),
    "en": (
        ">Order page<",
        ">Welcome greeting<",
        "Opening line in italics, shown large.",
        ">Hero title<",
        ">Photo caption<",
        ">Baker’s name<",
        ">Show baker’s tip<",
        "After 'Mijn naam is' and your name. Empty = the sentence in the example.",
        ">Backoffice branding<",
        ">Cancellation text<",
        ">2/4 cards<",
        'title="Move up"',
        'title="Move down"',
        ">Signature<",
        ">Add card<",
        "Max 5 MB. Automatically scaled down to max 800px.",
    ),
    "de": (
        ">Bestellseite<",
        ">Begrüßung<",
        "Einleitungssatz in Kursivschrift, groß dargestellt.",
        ">Hero-Titel<",
        ">Fotounterschrift<",
        ">Name des Bäckers<",
        ">Tipp vom Bäcker anzeigen<",
        "Nach „Mijn naam is“ und deinem Namen. Leer = der Satz im Beispiel.",
        ">Backoffice-Branding<",
        ">Stornierungstext<",
        ">2/4 Karten<",
        'title="Nach oben"',
        'title="Nach unten"',
        ">Unterschrift<",
        ">Karte hinzufügen<",
        "Max. 5 MB. Wird automatisch auf max. 800 px verkleinert.",
    ),
    "fr": (
        ">Page de commande<",
        ">Message de bienvenue<",
        "Phrase d’accroche en italique, affichée en grand.",
        ">Titre principal<",
        ">Légende de la photo<",
        ">Nom du boulanger<",
        ">Afficher le conseil du boulanger<",
        "Après « Mijn naam is » et votre nom. Vide = la phrase de l’exemple.",
        ">Image de marque du back-office<",
        ">Texte d’annulation<",
        ">2/4 cartes<",
        'title="Monter"',
        'title="Descendre"',
        ">Signature<",
        ">Ajouter une carte<",
        "5 Mo max. Réduite automatiquement à 800 px max.",
    ),
}

GEEN_KAART = {
    "nl": "Kaart niet gevonden.",
    "en": "Card not found.",
    "de": "Karte nicht gefunden.",
    "fr": "Carte introuvable.",
}
GEEN_AFBEELDING = {
    "nl": "Afbeelding is verplicht.",
    "en": "An image is required.",
    "de": "Ein Bild ist erforderlich.",
    "fr": "Une image est obligatoire.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenTekstenTaalTests(BestellingTaalTestCase):
    @staticmethod
    def _plaatje(naam: str) -> SimpleUploadedFile:
        buf = BytesIO()
        Image.new("RGB", (40, 30), color="blue").save(buf, format="JPEG")
        return SimpleUploadedFile(naam, buf.getvalue(), content_type="image/jpeg")

    def setUp(self) -> None:
        super().setUp()
        self.tenant.welcome_screen_enabled = True
        self.tenant.save()
        self.url = reverse("core:settings_tab", kwargs={"tab": "teksten"})
        for nummer in (1, 2):
            ShowcaseCard.objects.create(
                tenant=self.tenant,
                image=self._plaatje(f"proef{nummer}.jpg"),
                quote=f"Eigen tekst {nummer}",
                sort_order=nummer,
            )

    def _html(self, taal: str) -> str:
        return re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)

    def test_tab_per_taal(self) -> None:
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Eigen tekst 1", html, taal)
            if taal != "nl":
                for nl in set(TEKSTEN["nl"]) - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_kaartmeldingen_per_taal(self) -> None:
        for taal in TALEN:
            antwoord = self.client_voor(taal).post(
                self.url, {"action": "delete_showcase", "showcase_id": "999999"}, follow=True
            )
            self.assertIn(GEEN_KAART[taal], antwoord.content.decode(), taal)
            antwoord = self.client_voor(taal).post(
                self.url, {"action": "add_showcase", "showcase_quote": "Tekst"}, follow=True
            )
            self.assertIn(GEEN_AFBEELDING[taal], antwoord.content.decode(), taal)
