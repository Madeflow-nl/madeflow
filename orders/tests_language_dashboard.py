"""Het startscherm van de bestellingen (dashboard) in vier talen (BO04T017 en verder)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from orders.tests_language_hulp import BestellingTaalTestCase

TEGELS = {
    "nl": (
        "1 bestellingen deze week",
        "Omzet deze week",
        "+50% vs vorige week",
        "Openstaand",
        "Bezoekers webshop",
        "Binnenkort beschikbaar",
        "Vandaag: 2 / Morgen: 0",
    ),
    "en": (
        "1 orders this week",
        "Revenue this week",
        "+50% vs last week",
        "Outstanding",
        "Webshop visitors",
        "Coming soon",
        "Today: 2 / Tomorrow: 0",
    ),
    "de": (
        "1 Bestellungen diese Woche",
        "Umsatz diese Woche",
        "+50% ggü. Vorwoche",
        "Offen<",
        "Webshop-Besucher",
        "Bald verfügbar",
        "Heute: 2 / Morgen: 0",
    ),
    "fr": (
        "1 commandes cette semaine",
        "Chiffre d’affaires cette semaine",
        "+50% par rapport à la semaine dernière",
        "À encaisser",
        "Visiteurs de la boutique en ligne",
        "Bientôt disponible",
        "Aujourd’hui : 2 / Demain : 0",
    ),
}
ALLEEN_NL = (
    ">Omzet deze week<",
    "vs vorige week",
    ">Openstaand<",
    ">Bezoekers webshop<",
    ">Binnenkort beschikbaar<",
    "Vandaag: 2",
    "bestellingen deze week",
)


@override_settings(ALLOWED_HOSTS=["*"])
class DashboardTegelsTaalTests(BestellingTaalTestCase):
    def test_kop_en_tegels_per_taal(self) -> None:
        self.maak_bestelling(total=Decimal("30.00"))
        vorige_week = timezone.now() - timedelta(days=7)
        self.maak_bestelling(total=Decimal("20.00"), order_date=vorige_week)
        for taal, regels in TEGELS.items():
            html = self.pagina(taal, reverse("orders:dashboard"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


SECTIES = {
    "nl": (
        "Nieuwe bestellingen",
        "Je hebt <strong>",
        "ontvangen, waarvan",
        "Sinds laatste bezoek",
        'title="Alleen met opmerking">Opm<',
        "Actie vereist",
        "waar actie op nodig is",
        ">Alle<",
        ">Inplannen<",
    ),
    "en": (
        "New orders",
        "You have received <strong>",
        "of which",
        "Since last visit",
        'title="Only with a note">Note<',
        "Action required",
        "that need action",
        ">All<",
        ">Schedule<",
    ),
    "de": (
        "Neue Bestellungen",
        "Du hast <strong>",
        "davon",
        "Seit dem letzten Besuch",
        'title="Nur mit Anmerkung">Anm.<',
        "Aktion erforderlich",
        "Handlungsbedarf besteht",
        ">Alle<",
        ">Einplanen<",
    ),
    "fr": (
        "Nouvelles commandes",
        "Vous avez reçu <strong>",
        "dont",
        "Depuis la dernière visite",
        'title="Uniquement avec remarque">Rem.<',
        "Action requise",
        "une action :",
        ">Toutes<",
        ">Planifier<",
    ),
}
SECTIES_ALLEEN_NL = (
    "Nieuwe bestellingen",
    "ontvangen, waarvan",
    "Sinds laatste bezoek",
    "Alleen met opmerking",
    "waar actie",
)


@override_settings(ALLOWED_HOSTS=["*"])
class DashboardSectiesTaalTests(BestellingTaalTestCase):
    def test_sectiekoppen_per_taal(self) -> None:
        for _ in range(2):
            self.maak_bestelling(is_seen=False, pickup_date=None)
        for taal, regels in SECTIES.items():
            html = self.pagina(taal, reverse("orders:dashboard"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in SECTIES_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


BERICHTEN = {
    "nl": (
        "Je hebt <strong>0 nieuwe berichten</strong> via het contactformulier.",
        ">Ongelezen<",
        ">Beantwoord<",
        "Markeer als gezien",
        ">Pakbonnen<",
        "Nog geen berichten",
        "Het contactformulier komt binnenkort.",
    ),
    "en": (
        "You have <strong>0 new messages</strong> via the contact form.",
        ">Unread<",
        ">Answered<",
        "Mark as seen",
        ">Packing slips<",
        "No messages yet",
        "The contact form is coming soon.",
    ),
    "de": (
        "Du hast <strong>0 neue Nachrichten</strong> über das Kontaktformular.",
        ">Ungelesen<",
        ">Beantwortet<",
        "Als gesehen markieren",
        ">Lieferscheine<",
        "Noch keine Nachrichten",
        "Das Kontaktformular kommt bald.",
    ),
    "fr": (
        "Vous avez <strong>0 nouveau message</strong> via le formulaire de contact.",
        ">Non lus<",
        ">Répondus<",
        "Marquer comme vu",
        ">Bons de livraison<",
        "Pas encore de messages",
        "Le formulaire de contact arrive bientôt.",
    ),
}
BERICHTEN_ALLEEN_NL = (
    "via het contactformulier",
    ">Ongelezen<",
    ">Beantwoord<",
    "Markeer als gezien",
    ">Pakbonnen<",
    "Nog geen berichten",
    "komt binnenkort",
)


@override_settings(ALLOWED_HOSTS=["*"])
class DashboardBerichtenTaalTests(BestellingTaalTestCase):
    def test_berichten_en_selectiebalk_per_taal(self) -> None:
        for taal, regels in BERICHTEN.items():
            html = self.pagina(taal, reverse("orders:dashboard"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in BERICHTEN_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)


TABEL = {
    "nl": (
        ">Inplannen</span>",
        "Datum kiezen",
        "Pakbon printen",
        "Markeer als gezien",
        "Afhalen </td>",
        ">Nieuw<",
    ),
    "en": (
        ">Schedule</span>",
        "Choose date",
        "Print packing slip",
        "Mark as seen",
        "Collection </td>",
        ">New<",
    ),
    "de": (
        ">Einplanen</span>",
        "Datum wählen",
        "Lieferschein drucken",
        "Als gesehen markieren",
        "Abholung </td>",
        ">Neu<",
    ),
    "fr": (
        ">Planifier</span>",
        "Choisir la date",
        "Imprimer le bon de livraison",
        "Marquer comme vu",
        "Retrait </td>",
        ">Nouveau<",
    ),
}
TABEL_ALLEEN_NL = (
    ">Inplannen</span>",
    "Datum kiezen",
    "Pakbon printen",
    "Afhalen </td>",
    ">Nieuw<",
    "Detail openen",
)
LEEG = {
    "nl": (
        "Alles bijgewerkt",
        "Er zijn geen nieuwe bestellingen.",
        "Er zijn geen orders die actie nodig hebben.",
    ),
    "en": ("All caught up", "There are no new orders.", "There are no orders that need action."),
    "de": (
        "Alles aktuell",
        "Es gibt keine neuen Bestellungen.",
        "Es gibt keine Bestellungen, die Handlungsbedarf haben.",
    ),
    "fr": (
        "Tout est à jour",
        "Il n’y a pas de nouvelles commandes.",
        "Il n’y a aucune commande qui nécessite une action.",
    ),
}


@override_settings(ALLOWED_HOSTS=["*"])
class DashboardTabellenTaalTests(BestellingTaalTestCase):
    def test_tabellen_per_taal(self) -> None:
        self.maak_bestelling(is_seen=False)
        self.maak_bestelling(fulfilment_type="delivery", pickup_date=None)
        for taal, regels in TABEL.items():
            html = self.pagina(taal, reverse("orders:dashboard"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
            if taal != "nl":
                for tekst in TABEL_ALLEEN_NL:
                    with self.subTest(taal=taal, nl=tekst):
                        self.assertNotIn(tekst, html)

    def test_lege_standen_per_taal(self) -> None:
        for taal, regels in LEEG.items():
            html = self.pagina(taal, reverse("orders:dashboard"))
            for regel in regels:
                with self.subTest(taal=taal, regel=regel):
                    self.assertIn(regel, html)
