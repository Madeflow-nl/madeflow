"""Instellingen, tabblad Bedrijf in vier talen (BO08T005 e.v.).

De Nederlandse tekst blijft de bron; de andere talen krijgen de vertaling en de Nederlandse
tekst is er weg. Bedrijfsnaam, adres en andere ingevoerde gegevens blijven zoals ingevoerd.
"""

from __future__ import annotations

import re

from django.contrib.auth.models import User
from django.test import override_settings
from django.urls import reverse

from core.models import TenantStaff
from orders.tests_language_hulp import BestellingTaalTestCase

PAGINA = {
    "nl": (
        ">Bedrijfsgegevens<",
        ">Land<",
        ">Bakkerijnaam<",
        ">Juridische bedrijfsnaam<",
        ">KVK nummer<",
        ">BTW nummer<",
        ">Notificatie e-mail<",
        ">Bestelprefix<",
    ),
    "en": (
        ">Company details<",
        ">Country<",
        ">Bakery name<",
        ">Legal company name<",
        ">KvK number<",
        ">VAT number<",
        ">Notification email<",
        ">Order prefix<",
    ),
    "de": (
        ">Firmendaten<",
        ">Land<",
        ">Name der Bäckerei<",
        ">Rechtlicher Firmenname<",
        ">KvK-Nummer<",
        ">MwSt.-Nummer<",
        ">Benachrichtigungs-E-Mail<",
        ">Bestellpräfix<",
    ),
    "fr": (
        ">Informations sur l’entreprise<",
        ">Pays<",
        ">Nom de la boulangerie<",
        ">Raison sociale<",
        ">Numéro KvK<",
        ">Numéro de TVA<",
        ">E-mail de notification<",
        ">Préfixe de commande<",
    ),
}
# Het blok "Platform instellingen" ziet alleen MadeFlow zelf (PLAN_BACKOFFICE_OPRUIMEN COMMIT_4).
PLATFORM = {
    "nl": (">Platform instellingen<", ">Alleen lezen<", ">Platform beheer<"),
    "en": (">Platform settings<", ">Read-only<", ">Platform management<"),
    "de": (">Plattform-Einstellungen<", ">Nur lesen<", ">Plattformverwaltung<"),
    "fr": (">Paramètres de la plateforme<", ">Lecture seule<", ">Gestion de la plateforme<"),
}
GOOGLE = {
    "nl": (
        "Recensies verversen",
        "Verwijder koppeling",
        "Bakkerij opzoeken...",
        "Alsnog koppelen",
        "beoordelingen",
    ),
    "en": (
        "Refresh reviews",
        "Remove connection",
        "Looking for your bakery...",
        "Connect anyway",
        "review(s)",
    ),
    "de": (
        "Rezensionen aktualisieren",
        "Verbindung entfernen",
        "Deine Bäckerei wird gesucht...",
        "Trotzdem verbinden",
        "Bewertung(en)",
    ),
    "fr": (
        "Actualiser les avis",
        "Supprimer la connexion",
        "Recherche de votre boulangerie...",
        "Connecter quand même",
        "avis",
    ),
}
FOUT = {
    "nl": "Bestelprefix: 2 tot 5 tekens, alleen hoofdletters en cijfers (bijvoorbeeld TST of JOR).",
    "en": "Order prefix: 2 to 5 characters, capital letters and digits only (for example TST or JOR).",
    "de": "Bestellpräfix: 2 bis 5 Zeichen, nur Großbuchstaben und Ziffern (zum Beispiel TST oder JOR).",
    "fr": "Préfixe de commande : 2 à 5 caractères, majuscules et chiffres uniquement (par exemple TST ou JOR).",
}
GEEN_KOPPELING = {
    "nl": "Er is nog geen Google-koppeling.",
    "en": "There is no Google connection yet.",
    "de": "Es besteht noch keine Google-Verbindung.",
    "fr": "Aucune connexion Google n’est encore établie.",
}


@override_settings(ALLOWED_HOSTS=["*"])
class InstellingenBedrijfTaalTests(BestellingTaalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.tenant.name = "Bakkerij Proef"
        self.tenant.company_address = "Proefstraat 1"
        self.tenant.save()
        self.url = reverse("core:settings_tab", kwargs={"tab": "bedrijf"})

    def test_tabblad_per_taal(self) -> None:
        for taal, teksten in PAGINA.items():
            html = re.sub(r"<!--.*?-->", "", self.pagina(taal, self.url), flags=re.S)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))
            self.assertIn("Bakkerij Proef", html, taal)
            self.assertIn("Proefstraat 1", html, taal)
            if taal != "nl":
                for nl in set(PAGINA["nl"]) - set(teksten):
                    self.assertNotIn(nl, html, (taal, nl))
                self.assertNotIn("Hier komen nieuwe bestellingen", html, taal)
                self.assertNotIn("Wijziging geldt alleen", html, taal)

    def test_platformblok_alleen_voor_madeflow_per_taal(self) -> None:
        for taal, teksten in PLATFORM.items():
            html = self.pagina(taal, self.url)
            for tekst in teksten:
                self.assertNotIn(tekst, html, (taal, tekst))
            User.objects.filter(username=f"bestelling_{taal}_{TenantStaff.ROLE_OWNER}").update(
                is_superuser=True
            )
            html = self.pagina(taal, self.url)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))

    def test_google_kaart_per_taal(self) -> None:
        for taal, teksten in GOOGLE.items():
            html = self.pagina(taal, self.url)
            for tekst in teksten:
                self.assertIn(tekst, html.replace("\\u002D", "-"), (taal, tekst))
            if taal != "nl":
                for nl in GOOGLE["nl"]:
                    self.assertNotIn(nl, html, (taal, nl))
                self.assertNotIn("Zelf zoeken", html, taal)

    def test_hints_per_taal(self) -> None:
        verwacht = {
            "en": ("New orders arrive here", "A change only applies to new orders"),
            "de": ("Hier gehen neue Bestellungen ein", "Eine Änderung gilt nur für neue"),
            "fr": ("Les nouvelles commandes arrivent ici", "La modification ne s’applique"),
        }
        for taal, teksten in verwacht.items():
            html = self.pagina(taal, self.url)
            for tekst in teksten:
                self.assertIn(tekst, html, (taal, tekst))

    @staticmethod
    def _toast(html: str) -> str:
        return html.replace("\\u002D", "-").replace("\\u0027", "'")

    def test_meldingen_per_taal(self) -> None:
        for taal in PAGINA:
            fout = self.client_voor(taal).post(
                self.url, {"name": "Bakkerij Proef", "order_prefix": "a"}, follow=True
            )
            self.assertIn(FOUT[taal], self._toast(fout.content.decode()), taal)
            geen = self.client_voor(taal).post(self.url, {"action": "ververs_reviews"}, follow=True)
            self.assertIn(GEEN_KOPPELING[taal], self._toast(geen.content.decode()), taal)
