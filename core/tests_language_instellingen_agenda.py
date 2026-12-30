"""Instellingen, tabblad Agenda (website) in vier talen (BO08T055 e.v.).

Titel, tijd en tekst van een activiteit zijn invoer van de bakker en blijven zoals ingevoerd.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from core.test_base import AgendaEnBioAanMixin
from orders.tests_language_hulp import BestellingTaalTestCase
from website_agenda.models import AgendaItem

TALEN = ("nl", "en", "de", "fr")

TEKSTEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Agenda (website)<",
        ">+ Activiteit toevoegen<",
        "Items in het verleden blijven bewaard als terugblik.",
        ">Nieuwe activiteit<",
        ">Komend<",
        ">Geweest<",
        ">Gepubliceerd<",
        ">Verborgen<",
        ">Publiceren<",
        "Gratis",
        ">Organisator<",
        ">Volledige tekst<",
        ">Foto of poster<",
        ">Link achter de knop<",
        ">Gepubliceerd op de website<",
        "confirm('Agenda-item verwijderen?')",
    ),
    "en": (
        ">Events (website)<",
        ">+ Add event<",
        "Past items are kept as a look back.",
        ">New event<",
        ">Coming up<",
        ">Past<",
        ">Published<",
        ">Hidden<",
        ">Publish<",
        "Free",
        ">Organiser<",
        ">Full text<",
        ">Photo or poster<",
        ">Link behind the button<",
        ">Published on the website<",
        "confirm('Delete this event?')",
    ),
    "de": (
        ">Termine (Website)<",
        ">+ Veranstaltung hinzufügen<",
        "Vergangene Einträge bleiben als Rückblick erhalten.",
        ">Neue Veranstaltung<",
        ">Demnächst<",
        ">Vergangen<",
        ">Veröffentlicht<",
        ">Verborgen<",
        ">Veröffentlichen<",
        "Kostenlos",
        ">Veranstalter<",
        ">Volltext<",
        ">Foto oder Poster<",
        ">Link hinter der Schaltfläche<",
        ">Auf der Website veröffentlicht<",
        "confirm('Diese Veranstaltung löschen?')",
    ),
    "fr": (
        ">Agenda (site web)<",
        ">+ Ajouter un événement<",
        "Les éléments passés sont conservés en guise de rétrospective.",
        ">Nouvel événement<",
        ">À venir<",
        ">Passés<",
        ">Publié<",
        ">Masqué<",
        ">Publier<",
        "Gratuit",
        ">Organisateur<",
        ">Texte complet<",
        ">Photo ou affiche<",
        ">Lien derrière le bouton<",
        ">Publié sur le site<",
        "confirm('Supprimer cet événement ?')",
    ),
}

MELDINGEN: dict[str, tuple[str, str, str]] = {
    "nl": (
        "Agenda-item niet gevonden.",
        'Agenda-item "Lunch" is nu verborgen.',
        'Agenda-item "Lunch" verwijderd.',
    ),
    "en": ("Event not found.", 'Event "Lunch" is now hidden.', 'Event "Lunch" deleted.'),
    "de": (
        "Veranstaltung nicht gefunden.",
        "Veranstaltung „Lunch“ ist jetzt verborgen.",
        "Veranstaltung „Lunch“ gelöscht.",
    ),
    "fr": (
        "Événement introuvable.",
        "L’événement « Lunch » est maintenant masqué.",
        "Événement « Lunch » supprimé.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenAgendaTaalTests(AgendaEnBioAanMixin, BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "agenda"})
        vandaag = timezone.localdate()
        AgendaItem.objects.create(
            tenant=self.tenant,
            title="Eigen activiteit",
            date=vandaag + timedelta(days=5),
            is_published=True,
        )
        AgendaItem.objects.create(
            tenant=self.tenant,
            title="Oude activiteit",
            date=vandaag - timedelta(days=5),
            is_published=False,
        )

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html)))

    def test_tab_per_taal(self) -> None:
        for taal, teksten in TEKSTEN.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Eigen activiteit", html, taal)
            if taal != "nl":
                for nl in set(TEKSTEN["nl"]) - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_meldingen_per_taal(self) -> None:
        for taal in TALEN:
            client = self.client_voor(taal)
            antwoord = client.post(self.url, {"action": "toggle", "item_id": "999999"}, follow=True)
            self.assertIn(MELDINGEN[taal][0], self._toast(antwoord.content.decode()), taal)
            item = AgendaItem.objects.create(
                tenant=self.tenant, title="Lunch", date=timezone.localdate(), is_published=True
            )
            antwoord = client.post(
                self.url, {"action": "toggle", "item_id": str(item.pk)}, follow=True
            )
            self.assertIn(MELDINGEN[taal][1], self._toast(antwoord.content.decode()), taal)
            antwoord = client.post(
                self.url, {"action": "delete", "item_id": str(item.pk)}, follow=True
            )
            self.assertIn(MELDINGEN[taal][2], self._toast(antwoord.content.decode()), taal)
