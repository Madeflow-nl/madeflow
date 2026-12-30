"""Instellingen, tabblad FAQ in vier talen (BO08T049 e.v.).

De vragen en antwoorden van de bakker staan in de database en blijven zoals ingevoerd. De teksten
van het script zelf staan in ``tests-browser/unit/faq-editor-talen.spec.js``.
"""

from __future__ import annotations

import re

from django.test import override_settings
from django.urls import reverse

from orders.tests_language_hulp import BestellingTaalTestCase

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">+ Vraag toevoegen<",
        ">Toon FAQ op homepage<",
        ">De FAQ-sectie is niet zichtbaar op je homepage.<",
        ">Beheer de veelgestelde vragen op je webshop.<",
        ">Nog geen veelgestelde vragen. Voeg je eerste vraag toe.<",
        'title="Omhoog"',
        'title="Vet"',
        'title="Opsomming"',
        ">Toon bij bestellen<",
        ">Toon deze vraag op de bestelpagina.<",
        "editingId ? 'Vraag bewerken' : 'Nieuwe vraag'",
        "editingId ? 'Opslaan' : 'Toevoegen'",
    ),
    "en": (
        ">+ Add question<",
        ">Show FAQ on homepage<",
        ">The FAQ section is not visible on your homepage.<",
        ">Manage the frequently asked questions on your online shop.<",
        ">No frequently asked questions yet. Add your first question.<",
        'title="Move up"',
        'title="Bold"',
        'title="Bulleted list"',
        ">Show when ordering<",
        ">Show this question on the order page.<",
        "editingId ? 'Edit question' : 'New question'",
        "editingId ? 'Save' : 'Add'",
    ),
    "de": (
        ">+ Frage hinzufügen<",
        ">FAQ auf der Startseite anzeigen<",
        ">Der FAQ-Bereich ist auf deiner Startseite nicht sichtbar.<",
        ">Verwalte die häufig gestellten Fragen in deinem Onlineshop.<",
        ">Noch keine häufig gestellten Fragen. Füge deine erste Frage hinzu.<",
        'title="Nach oben"',
        'title="Fett"',
        'title="Aufzählung"',
        ">Beim Bestellen anzeigen<",
        ">Diese Frage auf der Bestellseite anzeigen.<",
        "editingId ? 'Frage bearbeiten' : 'Neue Frage'",
        "editingId ? 'Speichern' : 'Hinzufügen'",
    ),
    "fr": (
        ">+ Ajouter une question<",
        ">Afficher la FAQ sur la page d’accueil<",
        ">La section FAQ n’est pas visible sur votre page d’accueil.<",
        ">Gérez les questions fréquentes de votre boutique en ligne.<",
        ">Pas encore de questions fréquentes. Ajoutez votre première question.<",
        'title="Monter"',
        'title="Gras"',
        'title="Liste à puces"',
        ">Afficher lors de la commande<",
        ">Afficher cette question sur la page de commande.<",
        "editingId ? 'Modifier la question' : 'Nouvelle question'",
        "editingId ? 'Enregistrer' : 'Ajouter'",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenFaqTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "faq"})

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))

    def test_tab_per_taal(self) -> None:
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html.replace("\\u0027", "'"), (taal, tekst))
            if taal != "nl":
                for nl in set(TEKSTEN["nl"]) - set(teksten):
                    self.assertNotIn(nl, html.replace("\\u0027", "'"), (taal, nl))
