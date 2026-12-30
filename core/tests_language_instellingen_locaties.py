"""Instellingen, tabblad Locaties in vier talen (BO08T009 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Locatienamen, adressen en telefoonnummers zijn eigen inhoud en blijven staan.
"""

from __future__ import annotations

import re
from datetime import timedelta

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from orders.models import PickupLocation
from orders.tests_language_hulp import BestellingTaalTestCase

TABBLAD = {
    "nl": (
        "Afhaallocaties",
        "+ Locatie toevoegen",
        "Nieuwe locatie",
        "Vink aan welke betaalmethodes",
    ),
    "en": (
        "Collection points",
        "+ Add location",
        "New location",
        "Tick which payment methods",
    ),
    "de": (
        "Abholorte",
        "+ Standort hinzufügen",
        "Neuer Standort",
        "Hake an, welche Zahlungsarten",
    ),
    "fr": (
        "Points de retrait",
        "+ Ajouter un point de vente",
        "Nouveau point de vente",
        "Cochez les modes de paiement",
    ),
}
DAGEN = {"nl": "Ma", "en": "Mo", "de": "Mo", "fr": "Lu"}
TYPEN = {
    "nl": ("Winkel", "Markt", "Afhaalpunt", "Locatie"),
    "en": ("Shop", "Market", "Collection point", "Location"),
    "de": ("Shop", "Markt", "Abholstelle", "Standort"),
    "fr": ("Boutique", "Marché", "Point de retrait", "Lieu"),
}
TIJDELIJK = {
    "nl": "Tijdelijk: {van} t/m {tot}",
    "en": "Temporary: {van} to {tot}",
    "de": "Befristet: {van} bis {tot}",
    "fr": "Temporaire : du {van} au {tot}",
}
LEEG = {
    "nl": "Nog geen locaties toegevoegd",
    "en": "No locations added yet",
    "de": "Noch keine Standorte hinzugefügt",
    "fr": "Aucun point de vente ajouté pour le moment",
}
FOTO = {
    "nl": ("Bestand kiezen", "Draaien", "Geen bestand gekozen", "Draai 90 graden linksom"),
    "en": ("Choose file", "Rotate", "No file chosen", "Rotate 90 degrees anticlockwise"),
    "de": (
        "Datei auswählen",
        "Drehen",
        "Keine Datei ausgewählt",
        "Um 90 Grad gegen den Uhrzeigersinn drehen",
    ),
    "fr": (
        "Choisir un fichier",
        "Pivoter",
        "Aucun fichier choisi",
        "Pivoter de 90 degrés vers la gauche",
    ),
}
EXTRA_DAG = {
    "nl": (
        "Extra open dagen",
        "+ Extra dag toevoegen",
        "Deze extra dag verwijderen",
        "Een losse datum waarop",
    ),
    "en": (
        "Extra opening days",
        "+ Add extra day",
        "Remove this extra day",
        "A single date on which",
    ),
    "de": (
        "Zusätzliche Öffnungstage",
        "+ Zusätzlichen Tag hinzufügen",
        "Diesen zusätzlichen Tag entfernen",
        "Ein einzelnes Datum",
    ),
    "fr": (
        "Ouvertures exceptionnelles",
        "+ Ajouter un jour d’ouverture",
        "Supprimer ce jour d’ouverture",
        "Une date isolée",
    ),
}
ARIA = {
    "nl": "Extra dag {datum} verwijderen",
    "en": "Remove extra day {datum}",
    "de": "Zusätzlichen Tag {datum} entfernen",
    "fr": "Supprimer le jour d’ouverture du {datum}",
}
TIJDEN = {
    "nl": (">Van<", ">Tot<"),
    "en": (">From<", ">To<"),
    "de": (">Von<", ">Bis<"),
    "fr": (">De<", ">À<"),
}
VERWIJDERD = {
    "nl": '"{naam}" is verwijderd.',
    "en": '"{naam}" has been deleted.',
    "de": "„{naam}“ wurde gelöscht.",
    "fr": "« {naam} » a été supprimé.",
}
GEDEACTIVEERD = {
    "nl": '"{naam}" heeft 1 gekoppelde order en is gedeactiveerd in plaats van verwijderd.',
    "en": '"{naam}" has 1 linked order and was deactivated instead of deleted.',
    "de": "„{naam}“ hat 1 verknüpfte Bestellung und wurde deaktiviert statt gelöscht.",
    "fr": "« {naam} » a 1 commande liée et a été désactivé au lieu d’être supprimé.",
}
EINDDATUM = {
    "nl": "De einddatum mag niet vóór de begindatum liggen.",
    "en": "The end date cannot be before the start date.",
    "de": "Das Enddatum darf nicht vor dem Startdatum liegen.",
    "fr": "La date de fin ne peut pas précéder la date de début.",
}
VERLOPEN = {"nl": "Verlopen", "en": "Expired", "de": "Abgelaufen", "fr": "Expiré"}
EXTRA = {
    "nl": "Extra open:",
    "en": "Extra open:",
    "de": "Zusätzlich geöffnet:",
    "fr": "Ouverture exceptionnelle :",
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenLocatiesTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        vandaag = timezone.localdate()
        self.van = vandaag - timedelta(days=20)
        self.tot = vandaag - timedelta(days=10)
        self.extra = vandaag + timedelta(days=5)
        PickupLocation.objects.create(
            tenant=self.tenant,
            name="Markt Proefstad",
            type="market",
            address="Proefplein 1",
            available_from=self.van,
            available_until=self.tot,
            open_days=[1, 2],
            extra_open_days={self.extra.isoformat(): {"from": "08:00", "until": "13:00"}},
        )
        self.url = reverse("core:settings_tab", kwargs={"tab": "locaties"})

    def _html(self, taal: str) -> str:
        html = self.pagina(taal, self.url).replace("\\u002D", "-")
        return re.sub(r"<!--.*?-->", "", html, flags=re.S)

    def test_tabblad_per_taal(self) -> None:
        for taal, teksten in TABBLAD.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Markt Proefstad", html, taal)
            self.assertIn("Proefplein 1", html, taal)
            if taal != "nl":
                for nl in TABBLAD["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_locatiekaart_per_taal(self) -> None:
        for taal in TABBLAD:
            html = self._html(taal)
            tijdelijk = TIJDELIJK[taal].format(
                van=self.van.strftime("%d-%m-%Y"), tot=self.tot.strftime("%d-%m-%Y")
            )
            self.assertIn(tijdelijk, html, taal)
            self.assertIn(VERLOPEN[taal], html, taal)
            self.assertIn(EXTRA[taal], html, taal)
            self.assertIn(f'data-day="1">{DAGEN[taal]}</button>', html, taal)
            self.assertIn(f"'{DAGEN[taal]}'", html, taal)
            if taal != "nl":
                for nl in ("Tijdelijk:", "Verlopen", 'data-day="1">Ma<', "t/m"):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_typekeuze_per_taal(self) -> None:
        for taal, namen in TYPEN.items():
            html = self._html(taal)
            for naam in namen:
                self.assertIn(f">{naam}</option>", html, (taal, naam))
            if taal != "nl":
                for nl in TYPEN["nl"]:
                    if nl not in TYPEN[taal]:
                        self.assertNotIn(f">{nl}</option>", html, (taal, nl))

    def test_lege_staat_per_taal(self) -> None:
        PickupLocation.objects.filter(tenant=self.tenant).delete()
        for taal, tekst in LEEG.items():
            self.assertIn(tekst, self._html(taal), taal)

    def test_foto_upload_per_taal(self) -> None:
        for taal, teksten in FOTO.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in FOTO["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))

    def test_extra_dagen_per_taal(self) -> None:
        datum = self.extra.strftime("%d-%m-%Y")
        for taal, teksten in EXTRA_DAG.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn(f'aria-label="{ARIA[taal].format(datum=datum)}"', html, taal)
            compact = html.replace("> ", ">").replace(" <", "<")
            for tijd in TIJDEN[taal]:
                self.assertIn(tijd, compact, (taal, tijd))
            if taal != "nl":
                for nl in ("Extra open dagen", "Een losse datum", 'verwijderen"'):
                    self.assertNotIn(nl, html, (taal, nl))

    @staticmethod
    def _toast(html: str) -> str:
        return html.replace("\\u002D", "-").replace("\\u0027", "'").replace("\\u0022", '"')

    def test_verwijderen_meldingen_per_taal(self) -> None:
        for taal in TABBLAD:
            naam = f"Leeg {taal}"
            leeg = PickupLocation.objects.create(tenant=self.tenant, name=naam)
            antwoord = self.client_voor(taal).post(
                self.url, {"action": "delete", "location_id": str(leeg.pk)}, follow=True
            )
            self.assertIn(
                VERWIJDERD[taal].format(naam=naam), self._toast(antwoord.content.decode()), taal
            )
            naam = f"Bezet {taal}"
            bezet = PickupLocation.objects.create(tenant=self.tenant, name=naam)
            self.maak_bestelling(pickup_location=bezet)
            antwoord = self.client_voor(taal).post(
                self.url, {"action": "delete", "location_id": str(bezet.pk)}, follow=True
            )
            self.assertIn(
                GEDEACTIVEERD[taal].format(naam=naam), self._toast(antwoord.content.decode()), taal
            )

    def test_einddatum_melding_per_taal(self) -> None:
        for taal in TABBLAD:
            antwoord = self.client_voor(taal).post(
                self.url,
                {
                    "action": "create",
                    "name": "Nieuw",
                    "type": "shop",
                    "available_from": "2027-02-02",
                    "available_until": "2027-02-01",
                },
                follow=True,
            )
            self.assertIn(EINDDATUM[taal], self._toast(antwoord.content.decode()), taal)
