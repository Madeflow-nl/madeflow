"""Instellingen, tabblad Recepturen in vier talen (BO08T127 e.v.).

Alleen weergavetekst: de opgeslagen percentages, de invoermodus en het terugzetten van
receptverlies zijn niet geraakt.
"""

from __future__ import annotations

import re
from decimal import Decimal
from html import unescape

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase
from recipes.models import Recipe

RECEPTUREN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Standaard verliespercentages<",
        ">Productieverlies %<",
        "Deeg dat verloren gaat bij verwerking (plakt aan mixer, snijverlies, etc.).",
        ">Bakverlies %<",
        ">Gewichtsverlies door waterverdamping in de oven.<",
        ">Standaard invoermodus<",
        ">Gram<",
        ">Ingrediënten invoeren in grammen<",
        ">Bakkers %<",
        ">Ingrediënten invoeren als bakkers percentage<",
        ">Voorraad bijhouden<",
        ">Voorraad bijhouden aanzetten<",
        "Zet het voorraad-bijhouden aan voor de hele bakkerij: de geschatte voorraad en het tekort-signaal in de productie",
        ">Opslaan<",
        ">Annuleren<",
        ">Standaard verlies gewijzigd<",
        "Deze recepten hebben een eigen instelling. Aangevinkt = laten meebewegen naar de nieuwe standaard",
        'aria-label="Laat Proefbrood de standaard volgen"',
        ">Productieverlies<",
        ">Bakverlies<",
        ">Toepassen<",
    ),
    "en": (
        ">Default loss percentages<",
        ">Production loss %<",
        "Dough lost during processing (sticks to the mixer, cutting loss, etc.).",
        ">Bake loss %<",
        ">Weight loss through water evaporation in the oven.<",
        ">Default input mode<",
        ">Grams<",
        ">Enter ingredients in grams<",
        ">Baker's %<",
        ">Enter ingredients as a baker's percentage<",
        ">Track stock<",
        ">Turn on stock tracking<",
        "Turn on stock tracking for the whole bakery: the estimated stock and the shortage signal in production",
        ">Save<",
        ">Cancel<",
        ">Default loss changed<",
        "These recipes have their own setting. Ticked = let them follow the new default",
        'aria-label="Let Proefbrood follow the default"',
        ">Production loss<",
        ">Bake loss<",
        ">Apply<",
    ),
    "de": (
        ">Standard-Verlustprozente<",
        ">Produktionsverlust %<",
        "Teig, der bei der Verarbeitung verloren geht (klebt am Mixer, Schnittverlust usw.).",
        ">Backverlust %<",
        ">Gewichtsverlust durch Wasserverdunstung im Ofen.<",
        ">Standard-Eingabemodus<",
        ">Gramm<",
        ">Zutaten in Gramm eingeben<",
        ">Bäckerprozent<",
        ">Zutaten als Bäckerprozent eingeben<",
        ">Bestand verwalten<",
        ">Bestandsführung einschalten<",
        "Schalte die Bestandsführung für die ganze Bäckerei ein: der geschätzte Bestand und das Fehlmengen-Signal in der Produktion",
        ">Speichern<",
        ">Abbrechen<",
        ">Standardverlust geändert<",
        "Diese Rezepte haben eine eigene Einstellung. Angehakt = der neuen Vorgabe folgen lassen",
        'aria-label="Proefbrood der Vorgabe folgen lassen"',
        ">Produktionsverlust<",
        ">Backverlust<",
        ">Anwenden<",
    ),
    "fr": (
        ">Pourcentages de perte par défaut<",
        ">Perte de production %<",
        "Pâte perdue pendant la transformation (colle au pétrin, perte à la découpe, etc.).",
        ">Perte à la cuisson %<",
        ">Perte de poids due à l’évaporation de l’eau dans le four.<",
        ">Mode de saisie par défaut<",
        ">Grammes<",
        ">Saisir les ingrédients en grammes<",
        ">% boulanger<",
        ">Saisir les ingrédients en pourcentage boulanger<",
        ">Suivre le stock<",
        ">Activer le suivi du stock<",
        "Activez le suivi du stock pour toute la boulangerie : le stock estimé et le signal de manque en production",
        ">Enregistrer<",
        ">Annuler<",
        ">Perte par défaut modifiée<",
        "Ces recettes ont leur propre réglage. Coché = suivre la nouvelle valeur par défaut",
        'aria-label="Laisser Proefbrood suivre la valeur par défaut"',
        ">Perte de production<",
        ">Perte à la cuisson<",
        ">Appliquer<",
    ),
}

WAARSCHUWING = {
    "nl": "De standaard is opgeslagen, maar de recept-selectie kon niet worden toegepast. Open de instellingen opnieuw en probeer het nog eens.",
    "en": "The default was saved, but the recipe selection could not be applied. Reopen the settings and try again.",
    "de": "Die Vorgabe wurde gespeichert, aber die Rezeptauswahl konnte nicht angewendet werden. Öffne die Einstellungen erneut und versuche es noch einmal.",
    "fr": "La valeur par défaut a été enregistrée, mais la sélection de recettes n’a pas pu être appliquée. Rouvrez les paramètres et réessayez.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenRecepturenTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "recepturen"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def test_recepturen_met_afwijkend_recept(self) -> None:
        Recipe.objects.create(tenant=self.tenant, name="Proefbrood", production_loss=Decimal("9.0"))
        alle_nl = set(RECEPTUREN["nl"])
        for taal, teksten in RECEPTUREN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_waarschuwing_bij_mislukte_receptselectie(self) -> None:
        for taal, tekst in WAARSCHUWING.items():
            invoer = {
                "default_production_loss": "3.5",
                "default_bake_loss": "12",
                "default_input_mode": "gram",
                "reset_recipe_ids": "999999",
            }
            antwoord = self.client_voor(taal).post(self.url, invoer, follow=True)
            self.assertIn(tekst, unescape(self._toast(antwoord.content.decode())), taal)
