"""Instellingen, tabblad Google in vier talen (BO08T098 e.v.).

Alleen weergavetekst: de koppeling, de tokens en de synchronisatie zijn niet geraakt.
"""

from __future__ import annotations

import re
from html import unescape

from django.test import override_settings
from django.urls import reverse

from core.models import GoogleBusinessConfig
from orders.models import PickupLocation
from orders.tests_language_hulp import BestellingTaalTestCase

TALEN = ("nl", "en", "de", "fr")

NIET_GEKOPPELD: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Google-bedrijfsprofiel<",
        ">Niet gekoppeld<",
        "Koppel je Google-bedrijfsprofiel om openingstijden en sluitingen automatisch door te zetten.",
        ">Koppel Google-bedrijfsprofiel<",
    ),
    "en": (
        ">Google Business Profile<",
        ">Not connected<",
        "Connect your Google Business Profile to automatically send opening hours and closures.",
        ">Connect Google Business Profile<",
    ),
    "de": (
        ">Google-Unternehmensprofil<",
        ">Nicht verbunden<",
        "Verbinde dein Google-Unternehmensprofil, um Öffnungszeiten und Schließungen automatisch zu übertragen.",
        ">Google-Unternehmensprofil verbinden<",
    ),
    "fr": (
        ">Profil d’établissement Google<",
        ">Non connecté<",
        "Connectez votre profil d’établissement Google pour transmettre automatiquement horaires et fermetures.",
        ">Connecter le profil d’établissement Google<",
    ),
}

VERLOPEN: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Fout<",
        "Koppeling verlopen - koppel opnieuw om door te blijven synchroniseren.",
        ">Opnieuw koppelen<",
    ),
    "en": (
        ">Error<",
        "Connection expired - reconnect to keep syncing.",
        ">Reconnect<",
    ),
    "de": (
        ">Fehler<",
        "Verbindung abgelaufen - verbinde erneut, um weiter zu synchronisieren.",
        ">Erneut verbinden<",
    ),
    "fr": (
        ">Erreur<",
        "Connexion expirée - reconnectez-vous pour continuer la synchronisation.",
        ">Reconnecter<",
    ),
}

GEKOPPELD: dict[str, tuple[str, ...]] = {
    "nl": (
        ">Gekoppeld<",
        "Gekoppeld met Google-account<strong>Proefaccount</strong>.",
        "Nog niet gesynchroniseerd.",
        ">Ontkoppelen<",
        ">Locaties koppelen<",
        "Wijs per locatie het bijbehorende Google-profiel toe.",
        ">- Niet koppelen -<",
        "Deze locatie wordt niet naar Google gestuurd.",
        ">Opslaan<",
    ),
    "en": (
        ">Connected<",
        "Connected to Google account<strong>Proefaccount</strong>.",
        "Not synced yet.",
        ">Unlink<",
        ">Link locations<",
        "Assign the matching Google profile to each location.",
        ">- Do not link -<",
        "This location is not sent to Google.",
        ">Save<",
    ),
    "de": (
        ">Verbunden<",
        "Verbunden mit dem Google-Konto<strong>Proefaccount</strong>.",
        "Noch nicht synchronisiert.",
        ">Verknüpfung lösen<",
        ">Standorte verknüpfen<",
        "Weise jedem Standort das passende Google-Profil zu.",
        ">- Nicht verknüpfen -<",
        "Dieser Standort wird nicht an Google gesendet.",
        ">Speichern<",
    ),
    "fr": (
        ">Connecté<",
        "Connecté au compte Google<strong>Proefaccount</strong>.",
        "Pas encore synchronisé.",
        ">Délier<",
        ">Associer les lieux<",
        "Associez à chaque lieu le profil Google correspondant.",
        ">- Ne pas associer -<",
        "Ce lieu n’est pas envoyé à Google.",
        ">Enregistrer<",
    ),
}

VERWIJDERD = {
    "nl": "Google-koppeling verwijderd.",
    "en": "Google connection removed.",
    "de": "Google-Verbindung entfernt.",
    "fr": "Connexion Google supprimée.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenGoogleTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.url = reverse("core:settings_tab", kwargs={"tab": "google"})

    @staticmethod
    def _toast(html: str) -> str:
        return re.sub(r"\\u([0-9A-Fa-f]{4})", lambda m: chr(int(m.group(1), 16)), html)

    def _html(self, taal: str) -> str:
        html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
        return unescape(self._toast(re.sub(r"\s*<", "<", re.sub(r">\s+", ">", html))))

    def _controleer(self, verwacht: dict[str, tuple[str, ...]]) -> None:
        alle_nl = set(verwacht["nl"])
        for taal, teksten in verwacht.items():
            html = self._html(taal)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            if taal != "nl":
                for nl in alle_nl - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))

    def test_niet_gekoppeld(self) -> None:
        self._controleer(NIET_GEKOPPELD)

    def test_koppeling_verlopen(self) -> None:
        GoogleBusinessConfig.objects.create(
            tenant=self.tenant, is_active=False, last_error="token_expired"
        )
        self._controleer(VERLOPEN)

    def test_gekoppeld_met_locaties(self) -> None:
        GoogleBusinessConfig.objects.create(
            tenant=self.tenant,
            is_active=True,
            credentials={
                "account_name": "Proefaccount",
                "locations": [{"name": "locations/1", "title": "Winkel"}],
            },
        )
        PickupLocation.objects.create(tenant=self.tenant, name="Proefwinkel")
        self._controleer(GEKOPPELD)

    def test_geen_google_locaties(self) -> None:
        GoogleBusinessConfig.objects.create(
            tenant=self.tenant, is_active=True, credentials={"account_name": "Proefaccount"}
        )
        verwacht = {
            "nl": "Er zijn nog geen Google-locaties opgehaald. Ontkoppel en koppel opnieuw als dit blijft.",
            "en": "No Google locations have been fetched yet. Unlink and reconnect if this persists.",
            "de": "Es wurden noch keine Google-Standorte abgerufen. Löse die Verknüpfung und verbinde erneut, wenn das so bleibt.",
            "fr": "Aucun lieu Google n’a encore été récupéré. Déliez puis reconnectez si cela persiste.",
        }
        for taal, tekst in verwacht.items():
            self.assertIn(tekst, self._html(taal), taal)

    def test_ontkoppelen_melding_per_taal(self) -> None:
        for taal in TALEN:
            GoogleBusinessConfig.objects.update_or_create(
                tenant=self.tenant, defaults={"is_active": True, "credentials": {}}
            )
            antwoord = self.client_voor(taal).post(self.url, {"disconnect": "1"}, follow=True)
            self.assertIn(VERWIJDERD[taal], unescape(self._toast(antwoord.content.decode())), taal)
