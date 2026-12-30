"""Instellingen, tabblad Pakbon in vier talen (BO08T125 e.v.).

Alleen weergavetekst van het instellingenscherm: de pakbon-PDF, de opgeslagen waarden en de
keuzelijsten van het model blijven Nederlands.
"""

from __future__ import annotations

import re
from html import unescape

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

PAKBON: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Pakbon instellingen<",
        ">Papierformaat<",
        ">Compact<",
        ">Standaard<",
        ">Prijzen tonen op pakbon<",
        ">Pakbon koptekst regel 1<",
        "Tekst rechtsboven op de pakbon, naast het logo. Regelbreuken worden overgenomen.",
        ">Pakbon koptekst regel 2<",
        "Tweede koptekstregel rechtsboven op de pakbon. Regelbreuken worden overgenomen.",
        ">Print logo (optioneel)<",
        "Als leeg wordt het standaard logo gebruikt.",
        ">Sortering en weergave<",
        ">Sortering<",
        ">Naam<",
        ">Aantal besteld<",
        ">Richting<",
        ">Oplopend<",
        ">Aflopend<",
        'Toon "Gesorteerd op ..." onderaan pakbon',
        ">Voorbeeld<",
        "(Visuele approximatie - de echte pakbon-PDF is leidend.)",
        ">Aantal<",
        ">Opslaan<",
        ">Annuleren<",
    ),
    "en": (
        ">Packing slip settings<",
        ">Paper size<",
        ">Compact<",
        ">Default<",
        ">Show prices on packing slip<",
        ">Packing slip header line 1<",
        "Text at the top right of the packing slip, next to the logo. Line breaks are kept.",
        ">Packing slip header line 2<",
        "Second header line at the top right of the packing slip. Line breaks are kept.",
        ">Print logo (optional)<",
        "If empty, the default logo is used.",
        ">Sorting and display<",
        ">Sorting<",
        ">Name<",
        ">Quantity ordered<",
        ">Direction<",
        ">Ascending<",
        ">Descending<",
        'Show "Sorted by ..." at the bottom of the packing slip',
        ">Preview<",
        "(Visual approximation - the actual packing slip PDF is leading.)",
        ">Quantity<",
        ">Save<",
        ">Cancel<",
    ),
    "de": (
        ">Lieferschein-Einstellungen<",
        ">Papierformat<",
        ">Kompakt<",
        ">Standard<",
        ">Preise auf dem Lieferschein anzeigen<",
        ">Lieferschein-Kopfzeile 1<",
        "Text oben rechts auf dem Lieferschein, neben dem Logo. Zeilenumbrüche werden übernommen.",
        ">Lieferschein-Kopfzeile 2<",
        "Zweite Kopfzeile oben rechts auf dem Lieferschein. Zeilenumbrüche werden übernommen.",
        ">Druck-Logo (optional)<",
        "Wenn leer, wird das Standardlogo verwendet.",
        ">Sortierung und Anzeige<",
        ">Sortierung<",
        ">Name<",
        ">Bestellte Anzahl<",
        ">Richtung<",
        ">Aufsteigend<",
        ">Absteigend<",
        "„Sortiert nach ...“ unten auf dem Lieferschein anzeigen",
        ">Vorschau<",
        "(Visuelle Annäherung - das echte Lieferschein-PDF ist maßgebend.)",
        ">Anzahl<",
        ">Speichern<",
        ">Abbrechen<",
    ),
    "fr": (
        ">Paramètres du bon de livraison<",
        ">Format du papier<",
        ">Compact<",
        ">Par défaut<",
        ">Afficher les prix sur le bon de livraison<",
        ">Ligne d’en-tête 1 du bon de livraison<",
        "Texte en haut à droite du bon de livraison, à côté du logo. Les retours à la ligne sont conservés.",
        ">Ligne d’en-tête 2 du bon de livraison<",
        "Deuxième ligne d’en-tête en haut à droite du bon de livraison. Les retours à la ligne sont conservés.",
        ">Logo d’impression (facultatif)<",
        "Si le champ est vide, le logo par défaut est utilisé.",
        ">Tri et affichage<",
        ">Tri<",
        ">Nom<",
        ">Quantité commandée<",
        ">Sens<",
        ">Croissant<",
        ">Décroissant<",
        "Afficher « Trié par ... » en bas du bon de livraison",
        ">Aperçu<",
        "(Approximation visuelle - le PDF réel du bon de livraison fait foi.)",
        ">Quantité<",
        ">Enregistrer<",
        ">Annuler<",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenPakbonTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "pakbon"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def test_pakbon(self) -> None:
        alle_nl = set(PAKBON["nl"])
        for taal, teksten in PAKBON.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten) - {">Compact<"}:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_opgeslagen_waarden_blijven_nederlands(self) -> None:
        # De waarden van de keuzerondjes zijn technische codes en blijven gelijk in elke taal.
        for taal in ("nl", "en", "de", "fr"):
            html = self._html(taal)
            for waarde in (
                'value="sku"',
                'value="name"',
                'value="qty"',
                'value="asc"',
                'value="desc"',
            ):
                self.assertIn(waarde, html, (taal, waarde))

    def test_logo_fout_in_de_taal(self) -> None:
        verwacht = {
            "nl": "Print logo: ",
            "en": "Print logo: ",
            "de": "Druck-Logo: ",
            "fr": "Logo d’impression : ",
        }
        for taal, voorvoegsel in verwacht.items():
            client = self.client_voor(taal)
            invoer = {
                "packbon_paper_size": "A5",
                "packbon_sort_strategy": "sku",
                "packbon_sort_direction": "asc",
                "packbon_logo": SimpleUploadedFile("kapot.png", b"geen afbeelding", "image/png"),
            }
            html = unescape(
                self._toast(client.post(self.url, invoer, follow=True).content.decode())
            )
            self.assertIn(voorvoegsel, html, taal)
